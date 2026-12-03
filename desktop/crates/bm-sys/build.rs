// Builds libbmffi.dylib with the engine's own CMake tree (native/build-rust) and links it.
use std::path::{Path, PathBuf};
use std::process::Command;

fn run(cmd: &mut Command) {
    let status = cmd
        .status()
        .unwrap_or_else(|e| panic!("could not run {cmd:?}: {e}"));
    assert!(status.success(), "{cmd:?} failed with {status}");
}

fn watch_tree(path: &Path) {
    if !path.exists() {
        return;
    }
    println!("cargo:rerun-if-changed={}", path.display());
    if path.is_dir() {
        let Ok(entries) = std::fs::read_dir(path) else {
            return;
        };
        for entry in entries.flatten() {
            let child = entry.path();
            let name = entry.file_name();
            let name = name.to_string_lossy();
            if name.starts_with("build") || name == "target" || name == ".git" || name == ".cache" {
                continue;
            }
            watch_tree(&child);
        }
    }
}

fn main() {
    let manifest = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap());
    let repo = manifest.join("../../..").canonicalize().unwrap();
    let native = repo.join("native");
    let build = native.join("build-rust");
    if !build.join("CMakeCache.txt").exists() {
        run(Command::new("cmake")
            .arg("-S")
            .arg(&native)
            .arg("-B")
            .arg(&build)
            .args(["-G", "Ninja", "-DBM_APP_LIB=ON"]));
    }
    run(Command::new("cmake")
        .arg("--build")
        .arg(&build)
        .args(["--target", "bmffi"]));

    let lib = build.join("bmffi");
    println!("cargo:rustc-link-search=native={}", lib.display());
    println!("cargo:rustc-link-lib=dylib=bmffi");
    // For bm-sys's own test binary; dependents add the same rpath from DEP_BMFFI_LIBDIR.
    println!("cargo:rustc-link-arg=-Wl,-rpath,{}", lib.display());
    println!("cargo:libdir={}", lib.display()); // DEP_BMFFI_LIBDIR for the app crate
    // Recursively watch every source, header, shader and CMake file that libbmffi is built from
    // (Cargo's rerun-if-changed on a directory only checks that directory's own mtime, not nested files).
    let inputs = [
        "desktop/bmffi",
        "native/CMakeLists.txt",
        "native/core",
        "native/render",
        "native/film",
        "native/sound",
        "native/app/CMakeLists.txt",
        "native/app/bmapp",
    ];
    for dir in inputs {
        watch_tree(&repo.join(dir));
    }
}
