# BrickMotion Façade LM

A local Transformer samples the design for a two-storey storefront vignette. The
brief pins fields such as width, wall colour and window shape. A brick compiler
builds the sampled design with bonded walls, window units, cornices, pavement and
a rear cutaway. The native engine reimports the LDraw export, checks the assembled
geometry, then certifies each planned assembly move. Generation only publishes a
model after those checks pass.

## Try it

In the local web app, open **Generate**, select **BrickMotion Façade LM** under
**BrickGen**, and enter a storefront brief. Choose **Open in Studio Viewport** to
edit the result. This uses the existing local Vite bridge, Python environment and
native `bm` binary. The checkpoint is included under
[`native/data/brickstudio-ai`](../../native/data/brickstudio-ai).

Run the CLI from the repository root with the existing BrickGen environment,
PyTorch, Pillow, the local LDraw library and the built [native tools](../../native/README.md).

```sh
PYTHONPATH=python python/.venv/bin/python -m brickstudio_ai generate \
  '16-stud arched storefront with textured masonry, dark red walls, tan trim and a dark green awning' \
  --seed 31 --out .cache/brickstudio-ai/demo.ldr \
  --report .cache/brickstudio-ai/demo.audit.json \
  --plan-out .cache/brickstudio-ai/demo.plan.json \
  --bom .cache/brickstudio-ai/demo.csv --preview .cache/brickstudio-ai/demo.png
```

The brief supports 12, 16 or 20 studs, arched or rectangular upper windows,
smooth or textured masonry, flat or stepped parapets, named wall/trim/accent
colours, and an optional striped awning. The awning is a compiler control. The
Transformer samples unspecified fields from its seven-field design vocabulary.
The nouns “bakery” or “bookshop” identify the storefront domain. Interiors,
shop-specific props and lettering are outside this compiler's vocabulary. A
`--constraints` JSON object can pin fields when regenerating a design. Use
`--seed` to reproduce a sample or explore other completions.

## Examples and digital assembly

![Front and three-quarter views of three generated storefronts](storefronts.png)

| Example | Physical parts in BOM | Certified assembly moves | Exports |
| --- | ---: | ---: | --- |
| Brick Corner | 254 | 246/246 | [Model](brick-corner.ldr) · [BOM](brick-corner.csv) · [Audit](brick-corner.audit.json) |
| Sand Blue Bookshop | 203 | 197/197 | [Model](bookshop.ldr) · [BOM](bookshop.csv) · [Audit](bookshop.audit.json) |
| Stone Market | 262 | 252/252 | [Model](stone-market.ldr) · [BOM](stone-market.csv) · [Audit](stone-market.audit.json) |

All three examples stand in the native check, form one connected group and have
zero detected overlaps. A sweep across the 48 combinations of width, window
shape, masonry, parapet and awning passed full native certification with the
default palette, covering 11,220 moves. The planner seats framed windows as
preassembled units. The BOM counts the pane and its frame separately. Physical
assembly, clutch strength and part-colour availability remain unverified.

## What the model learned

The two-layer Transformer has 46,347 trainable parameters. It learns to complete
a partly specified façade program from local CAD observations. Extraction records
nearby opening moulds, local colours, embossed masonry, contiguous course widths
and visible top caps where the geometry provides evidence. These are local design
proxies. For example, the width label measures a wall course, and the roofline
label describes a visible cap. Missing labels are omitted during training.

The pilot extracted 421 distinct observations within source groups from 66
official-model and MOC source files. The training, validation and test splits
contain 33, 10 and 6 groups respectively. The extractor groups known creators,
set families and detectable near copies. Official designer identity and all
possible near copies could not be established. The forecast benchmark averages
within each group first, so a source with many similar windows has limited
influence.

| Model | Test log loss ↓ | Test top-1 accuracy ↑ |
| --- | ---: | ---: |
| Façade Transformer | 1.641 | 37.2% |
| Global frequency | 1.634 | 39.0% |
| Conditional frequency | 1.645 | 41.9% |

The checkpoint was selected on validation loss. Test results give no evidence of
a general advantage over frequency baselines. Roofline labels are especially
sparse, and visual craftsmanship has yet to be scored by builders. The CAD
results establish that the compiler and assembly gate can generate and check
variants. Training on builder-selected alternatives with the same compiler
would directly test whether learned choices improve the design.

These commands reproduce extraction and training from the local BrickMotion data.

```sh
PYTHONPATH=python python/.venv/bin/python -m brickstudio_ai.corpus
PYTHONPATH=python python/.venv/bin/python -m brickstudio_ai train \
  --corpus .cache/brickstudio-ai/corpus.jsonl --out .cache/brickstudio-ai/retrained.pt
PYTHONPATH=python python/.venv/bin/python -m pytest -q python/tests/test_brickstudio_ai.py
```

The corpus command uses the existing local technique atlas when available.
`--from-cad` extracts directly from the Studio and LDraw source files.
The [training report](../../native/data/brickstudio-ai/facade.training.json)
includes field-level counts and scores.
