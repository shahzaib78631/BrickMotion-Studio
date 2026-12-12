"""Hybrid Multimodal VLM/LLM Provider Adapter for BrickArchitect.

Supports:
  - `claude-cli` : Local `claude -p` CLI (reads local PNG images directly via file path, zero API key!)
  - `anthropic`  : Direct Anthropic Messages API (`ANTHROPIC_API_KEY`) with native vision support
  - `openai`     : Direct OpenAI Chat Completions API (`OPENAI_API_KEY`) with native vision support
  - `gemini`     : Direct Google Gemini REST API (`GEMINI_API_KEY` or `GOOGLE_API_KEY`) with vision
  - `offline`    : Deterministic heuristic analyzer (always available, zero network/latency)

`auto` selects the strongest available backend automatically (`anthropic` / `openai` / `gemini`
if an API key is present, else `claude-cli` if installed, else `offline`).
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
import urllib.error
import urllib.request


JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> dict[str, Any]:
    """Robustly extract a JSON object from raw model output or fenced code blocks."""
    cleaned = text.strip()
    m = JSON_BLOCK_RE.search(cleaned)
    if m:
        cleaned = m.group(1).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Fallback: find outermost balanced braces
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(cleaned[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    raise ValueError(f"Could not parse JSON object from VLM response: {text[:300]!r}")


def _encode_image_b64(path: Path) -> tuple[str, str]:
    suffix = path.suffix.lower()
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(suffix, "image/png")
    return mime, base64.b64encode(path.read_bytes()).decode("ascii")


class VLMClient:
    """Unified multimodal VLM/LLM client for design planning and visual art-director critique."""

    def __init__(self, backend: str = "auto", model: str | None = None, timeout_sec: int = 180):
        self.backend = self._resolve_backend(backend)
        self.model = model
        self.timeout_sec = timeout_sec

    @staticmethod
    def _resolve_backend(backend: str) -> str:
        b = backend.strip().lower()
        if b != "auto":
            return b
        if os.environ.get("ANTHROPIC_API_KEY"):
            return "anthropic"
        if os.environ.get("OPENAI_API_KEY"):
            return "openai"
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            return "gemini"
        if shutil.which("claude"):
            return "claude-cli"
        return "offline"

    @property
    def is_live(self) -> bool:
        return self.backend != "offline"

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        images: list[Path] | None = None,
    ) -> dict[str, Any]:
        """Run a multimodal (text + optional images) JSON completion."""
        images = [Path(p).resolve() for p in (images or []) if p and Path(p).exists()]
        if self.backend == "offline":
            raise RuntimeError("VLMClient is in offline mode")
        if self.backend == "claude-cli":
            raw = self._call_claude_cli(system_prompt, user_prompt, images)
        elif self.backend == "anthropic":
            raw = self._call_anthropic(system_prompt, user_prompt, images)
        elif self.backend == "openai":
            raw = self._call_openai(system_prompt, user_prompt, images)
        elif self.backend == "gemini":
            raw = self._call_gemini(system_prompt, user_prompt, images)
        else:
            raise ValueError(f"Unsupported VLM backend: {self.backend}")
        return extract_json(raw)

    def _call_claude_cli(self, system_prompt: str, user_prompt: str, images: list[Path]) -> str:
        prompt_parts = [system_prompt.strip(), "\n\n", user_prompt.strip()]
        if images:
            img_lines = "\n".join(f"- Read and inspect image file: {p}" for p in images)
            prompt_parts.append(
                "\n\nAttached visual references (use your Read tool to inspect every image carefully before answering):\n"
                + img_lines
            )
        prompt_parts.append("\n\nReturn ONLY a single valid JSON object inside a ```json block.")
        full_prompt = "".join(prompt_parts)
        cmd = [
            "claude",
            "-p",
            full_prompt,
            "--output-format",
            "text",
        ]
        if images:
            cmd.extend(["--allowedTools", "Read"])
        if self.model:
            cmd.extend(["--model", self.model])
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.timeout_sec,
            env=env,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"claude-cli failed ({proc.returncode}): {proc.stderr.strip()[:400]}")
        return proc.stdout

    def _call_anthropic(self, system_prompt: str, user_prompt: str, images: list[Path]) -> str:
        api_key = os.environ["ANTHROPIC_API_KEY"]
        content: list[dict[str, Any]] = []
        for p in images:
            mime, b64 = _encode_image_b64(p)
            content.append({
                "type": "image",
                "source": {"type": "base64", "media_type": mime, "data": b64},
            })
        content.append({"type": "text", "text": user_prompt + "\n\nReturn ONLY valid JSON."})
        payload = {
            "model": self.model or "claude-sonnet-4-20250514",
            "max_tokens": 4096,
            "system": system_prompt,
            "messages": [{"role": "user", "content": content}],
        }
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text")

    def _call_openai(self, system_prompt: str, user_prompt: str, images: list[Path]) -> str:
        api_key = os.environ["OPENAI_API_KEY"]
        content: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
        for p in images:
            mime, b64 = _encode_image_b64(p)
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            })
        payload = {
            "model": self.model or "gpt-4o",
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
        }
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]

    def _call_gemini(self, system_prompt: str, user_prompt: str, images: list[Path]) -> str:
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ["GOOGLE_API_KEY"]
        model = self.model or "gemini-2.5-pro"
        parts: list[dict[str, Any]] = [{"text": system_prompt + "\n\n" + user_prompt}]
        for p in images:
            mime, b64 = _encode_image_b64(p)
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["candidates"][0]["content"]["parts"][0]["text"]
