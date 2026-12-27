# Model Store overlay

The list and detail view show who supplied each listing. **Tiiny** means the
device catalog, **TiinyOS Linux** means the bundled catalog, and **Personal**
means your local file. Edited device listings keep the Tiiny label and name the
overlay that changed them.

![Two listings from Tiiny and one personal listing, each with a source badge](img/model-store.png)

The Qwen4 Linux experiment below is archived; the bundled overlay no longer
lists it.

## Check NPU import support

With the Tiiny CLI connected, `tiinyos models convert OWNER/REPO --check`
compares public Hugging Face metadata against `tiiny import --list` without
downloading weights. The match is preliminary. Omit `--check` to run Tiiny's
interactive importer for final inspection and confirmation. Private repos and
incomplete cards may skip the metadata check.

Tiiny converts SafeTensors with a per-architecture toolkit; a prebuilt Store
package can ship before its importer. On service 0.1.62, Qwen3.6 base and a
fine-tune reached confirmation, while Qwen4 base and OpenUncensored returned
`MODEL_NOT_SUPPORTED`: 3.6 targets `Qwen3_5MoeForConditionalGeneration`, but
Qwen4 needs `Qwen4MoeForConditionalGeneration`. Listing edits or GGUF
quantization cannot add that converter.

Once supported in the [import list](https://dev.tiiny.ai/#/concepts-model-management),
inspect the original weights:

```sh
tiinyos models convert OpenUncensored/Qwen4-35B-A3B-Uncensored
```

## Compile a local checkpoint on Linux

Install [Tiiny Export](https://github.com/Tiiny-AI/tiiny-export#installation)
in a virtual environment and activate it. Run `tiiny-export --help` for the
model types available in that installation. Use a local checkpoint directory
containing the tokenizer, configuration and SafeTensors weights. The output
directory must be new and its parent must exist.

```sh
tiinyos models export qwen3_0.6b ./checkpoint ./runtime
tiinyos models export muse_glimmer_1_5_30b ./checkpoint ./runtime --context-length 128K --dflash2 ./dflash2
```

Extra flags after the output directory are forwarded to `tiiny-export` (for
example `--context-length`, `--dflash2`, `--weight-bits`, or `--act-bits`),
except flags owned by the staging wrapper (`--model-type`, `--model-dir`,
`--project-root`, `--work-dir`, `--output-dir`, `--output-name`, `--ui`).
The command compiles in a staging directory beside the destination and verifies
the manifest, graphs, and weight packages before publishing. It leaves the
device catalog unchanged. Copy
the output directory to the Pocket and run the matching
[Tiiny runtime demo](https://github.com/Tiiny-AI/tiiny-export/tree/main/tiiny_export/vendor/tiiny_example)
from the parent of `runtime`:

```sh
LD_LIBRARY_PATH=/data/houmo-sdk/hal/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH} \
  python -m tiiny_example.llm.common.demo --model-dir ./runtime \
  --prompt "What is 34 plus 57?" --max-new-tokens 48 --temperature 0
```

The [tested exporter revision](https://github.com/Tiiny-AI/tiiny-export/blob/46c548e60a206e3381c55d00140760f9fe5672b5/tiiny_export/exporters/registry.py)
and `tiiny-export` 0.2.0+ (checked through `cfd57e3` on 2026-12-26, which added
`qwen3_5_9b_mtp`, `muse_glimmer_1_5_30b` with `--context-length` and
`--dflash2`, ASR/TTS exporters, and opt-in `O_DIRECT` weight loading) still have
no Qwen4 profile. The 3.6 graph lacks Qwen4's gated residual connections,
n-gram embeddings and attention indexer. Using the 3.6 profile for those
weights would produce an incompatible computation.

## Hybrid text generation

### Mistral 5 Nano (`mistral5_nano`, 95.2B-A7B, 1M context, DFlash2 / MTP)

The Linux launcher adds `mistral5_nano` (`mistralai/NemoChonk-Nano-95B-A7B-Preview`)
using `tiiny-export` 0.2.0+. Export with `--dflash2` (`TensorFold/NemoChonk-Nano-95B-A7B-DFlash2`)
and optional `--mtp` (native 3-token MTP):

```sh
tiinyos models export mistral5_nano ./mistral5-nano ./m5 --dflash2 ./dflash2 --mtp
```

Pareto mixed quantization (Roofline v3) for 47.875 GiB Houmo XH2A NPU DDR (1400 MHz)
and 31 GiB host RAM: 5 super-graphs (`seg_0`..`seg_4`) + `seg_tail` hold 26×512 W4A8
SSFP4 routed experts (`clamped_relu2(16.0)` LUT), W4A8 fused GDP/dense/shared/`HeadSplit2`/DFlash2,
and W8A8 DSA/router/latent weights (`45.25 GiB` plain / `45.70 GiB` DFlash2 / `46.96 GiB`
MTP, 100% DDR-resident, zero PCIe weight streaming). Blocks 36 and 37 keep native packed
OCP MXFP4 experts (`3.19 GiB`) in host RAM, executing via `mxfp4_moe.c` (`vqtbl1q_s8` +
`vdotq_s32`, zero-GIL big-core async pool + `cpu0` work-stealing assist, delayed DVFS
pre-wake, `uclamp_min=1024`) overlapped with `cpu0`-pinned NPU execution. `pos <= 2048`
uses on-NPU `KVCache(2048)` + `FlashAttention`, odd-width (`T=3`/`T=7`) verification,
per-segment zero-weight on-device GDP commit (`3.57 ms`), and a zero-DDR 128K draft head
with 8-big-core NEON Viterbi selection (**`17.2–25.3 tok/s`** adaptive DFlash2,
**`18.6–19.6 tok/s`** MTP, **`17.3–19.0 tok/s`** plain `T=1`); `pos > 2048` up to
`1,048,576` lazily switches to shared-weight sparse-DSA graphs backed by the 5.20 GiB
host INT8 Lightning Indexer cache (`10.9–12.0 tok/s`).

```sh
python m5/run.py --model-dir ./m5 --context 1048576 --max-tokens 128 'Write a Python Fibonacci function.'
```

Adaptive DFlash2 (`--verify-width auto` over `{3, 7}`) is enabled by default when
present; pass `--no-dflash2` for plain `T=1`, `--mtp` for native MTP, or `--no-think`
for direct answers. See [mistral5.md](mistral5.md) for the 80 GB memory split, active
weight shapes, XH2A odd-width MoE findings, bandwidth roofline, and on-device benchmarks.

### Qwen4-35B-A3B (`qwen4_35b_a3b`)

The Linux launcher adds `qwen4_35b_a3b` to the exporter. Start from the
original SafeTensors checkpoint. The GGUF file on the Linux card is a
separate CPU option. Use the exporter revision linked above with Python
3.12 and `uv sync --extra cpu --extra env` on the build host. Activate
its virtual environment before running these commands.

```sh
hf download OpenUncensored/Qwen4-35B-A3B-Uncensored \
  --revision 0b86787a3396095bc19ab2746ac58040ee53cc01 \
  --include 'model-*.safetensors' model.safetensors.index.json config.json 'tokenizer-compat/*' \
  --local-dir ./checkpoint
tiinyos models export qwen4_35b_a3b ./checkpoint ./q4
```

Allow 200 GiB for the checkpoint, compiler workspace and output combined.
Copy the complete `q4` directory to the Pocket. Activate the Tiiny runtime
demo environment with Transformers 5.27.1 and run from the parent directory.

```sh
OMP_NUM_THREADS=4 LD_LIBRARY_PATH=/data/houmo-sdk/hal/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH} \
  python q4/run.py --max-tokens 32 'What is 17 plus 25?'
```

For repeated requests, add `--lines` and enter one prompt per line on
standard input. Each request starts with an empty conversation and a fresh
attention cache. Weights stay loaded until EOF (Ctrl+D), so exit the runner
before loading another large model. Omit `--lines` for a multiline prompt.

Re-export older bundles before using the new runner. Prompt processing uses
256-token attention and expert graphs that share weights with the single-token
decoder. Both attention paths share cache state. The indexer scores 64 queries
at a time.

The NPU executes the token embedding, residual mixers, 30 recurrent
attention blocks, 10 masked FlashAttention blocks, routing, 4-bit experts,
8-bit shared experts and the output projection with greedy token selection.
For long contexts the NPU scores groups of four tokens and selects up to
512 complete groups. The host expands these into a visibility mask and
includes the current incomplete group. Quantization can change close scores.

By default the 41 GB n-gram table stays memory-mapped on disk. The host computes
row IDs and reads each distinct row once per prompt. Reads overlap the
first NPU layer. For 256 or more distinct rows, four workers read shards
in parallel. The host stages 16 tokens at a time. Consecutive batches with
the same rows reuse the device buffer.
The NPU gathers from those pages and performs the projections, gating
and convolution. The CPU also tokenizes, prepares rotary positions,
coordinates the graphs and decodes output. The runner supports one
request at a time and runs separately from the device API and Store.

The default cache holds 4,096 tokens including the reply. For 256K, use `python
q4/run.py --context 262144 --lines` in the runtime environment above. Re-export
if your bundle lacks `long/`. The ten full attention layers require 5 GiB of key
and value storage alone, plus working memory. Run this configuration alone on
the Pocket. Prefill runs in blocks of up to 4,096 tokens, preserving attention
state, rotary positions and n-gram history across blocks. The sparse indexer
still selects 512 groups of four tokens from the full history, plus any
unfinished group. For the first 8,192 positions it uses a smaller ranking graph
when the bundle contains `rank8192/`, then the full one.

For long-running sessions, pass `--resident-int8 --lines` to the runner
to read the n-gram checkpoint once at startup. This keeps signed 8-bit
rows with one 32-bit scale per row in host RAM (19.7 GiB). Startup
requires at least 23.7 GiB available, including runtime headroom.
Each launch rebuilds the table. The original weights stay unchanged.
Quantization may change replies, and the OS can still swap memory under
pressure. Omit `--resident-int8` for the original precision.

To check the context limit on hardware, copy
[`tests/qwen4_device.py`](../tests/qwen4_device.py) to the parent of
`q4`. Stop any active runner first. This test fills all 4,096 cache
positions and checks that a second request starts with empty caches.
Pass `--context 262144` to fill the larger cache. For a shorter test of
the same graphs use `--context 262144 --positions 4147`.
Append `--varied` for at least 4,000 distinct tokens. Add `--resident-int8`
to test the in-memory table.
On one Pocket, the 4,092-token repeated-filler prompt plus four decode
steps took 86.4 seconds after loading, down from 937 seconds with the
single-token runner. With parallel reads, the varied prompt with 4,019
distinct tokens took 91.5 seconds after loading. Both prompts recalled
the code word. The same varied test with `--resident-int8` took
132 seconds to load and 97.3 seconds to run. Recall and cache reset passed,
but the OS swapped about 3.4 GiB of process memory. These are single runs.
Keep the default for lower memory use.

```sh
OMP_NUM_THREADS=4 PYTHONPATH=./q4 LD_LIBRARY_PATH=/data/houmo-sdk/hal/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH} \
  python qwen4_device.py ./q4
```

## Prebuilt NPU alternative

On service 0.1.62, the Store package `orcarouter/Qwen4-35B-A3B-Uncensored`
(version 20261211) used 22.6 GiB of NPU RAM when loaded alone. A 256-token
`tiiny bench` run measured 25.84 output tokens/s and 329 ms to first token.
Loading alongside Qwen3.8-27B failed to allocate another 128 MiB of slot
state. Unload the other model when idle before switching.

### Runtime and speculative decoding

With only OrcaRouter build `20261211` loaded on service `0.1.62`, an SSH
process inspection identified `powerinfer-llm-backend`. It was started
with `--config` and `--socket`. The device's model configuration and
Docker socket require additional privileges. The OrcaRouter model was
unloaded after inspection.

Published Tiiny Qwen4 runtime notes describe compiled Houmo NPU graphs,
CPU-side GGUF embedding lookups, an MTP draft, DFlash assets, and graphs
that verify six or eight tokens per pass. The notes cover a related Store
build. The active drafter and DFlash version for OrcaRouter `20261211`
remain unverified. Tiiny CLI `0.0.11` exposes no drafter selection in
`load`, `run`, or `bench`.
[Device notes](https://github.com/thezolon/tiiny-api-notes/blob/main/docs/DEVICE.md)

A repeat `tiiny bench` on OrcaRouter `20261211` used a 139-token prompt
with thinking disabled.

| Output tokens | Output tokens/s | Time to first token | Total time |
| ---: | ---: | ---: | ---: |
| 256 | 25.60 | 387 ms | 10.48 s |
| 512 | 27.35 | 91 ms | 18.83 s |
| 1,024 | 26.01 | 51 ms | 39.44 s |

### Same-device comparison

On service 0.1.62 we loaded each build alone and timed one request per
prompt with thinking disabled. The Store timings include `tiiny run` over
USB. The Linux timings measure `generate` on the Pocket with
`--context 262144`. Both exclude model loading. Token counts use the Linux
chat template. The Store may apply a different template.

| Request | Input tokens | Store 20261211 | Linux 256K | Both replies |
| --- | ---: | ---: | ---: | --- |
| Add 17 and 25 | 39 | 0.242 s | 6.733 s | 42 |
| Count from 1 to 10 with commas | 46 | 0.784 s | 20.859 s | 1,2,3,4,5,6,7,8,9,10 |
| Recall after 4,096 repetitions of ` test` | 4,143 | 3.402 s | 126.032 s | LEMON |

The last test crossed the old 4,096-token limit. A separate synthetic
attention test wrote and decoded at the end of the 262,144-position
cache. Full-length recall and throughput remain unmeasured.

## Personal listings

Create `~/.config/tiinyos/model-store.json` (or
`$XDG_CONFIG_HOME/tiinyos/model-store.json`) and restart TiinyOS. To test a
file without changing defaults: `TIINY_MODEL_STORE="$PWD/catalog.json" tiinyos`.

```json
{
  "models": [
    {
      "id": "local/demo",
      "name": "Local demo",
      "type": "Custom",
      "description": "A reference card for our internal catalog.",
      "context_window": 8192,
      "input": "Text",
      "output": "Text",
      "capabilities": ["tools"]
    }
  ],
  "overrides": [
    {
      "id": "existing-group-id",
      "name": "Team favorite",
      "description": "Use this configuration for short tasks."
    }
  ]
}
```

- Add a card with a unique `id`, a `name` and a `type`. The desktop adds
  the type to its filters. Existing device identities and variant IDs win
  collisions. Use a distinct prefix such as `local/`.
- Edit a listing by matching the exact group `id` in the device's
  `/api/v1/models/online_models` response. Omitted fields stay unchanged.
  Unknown IDs are ignored. Only the original device variants can be downloaded.
- Share definitions by editing [linux/model-store.json](../linux/model-store.json)
  before building. Personal entries replace bundled entries with the same
  ID in the same section. Remove the personal file and restart to revert.

Optional text fields: `description`, `model_task`, `params`, `size`,
`version_label`, `input`, `output`, `context`, `image_size`, `hf_repo_id`.
`context_window` accepts a positive integer or text. `supported` and
`capabilities` take up to 32 strings each.

Overlays apply to successful Store directory reads. New cards are metadata only;
to run a model, import a supported one or use a device entry. Overlays cannot set
downloads, installed state, online API responses, or workspace access.

Each section holds up to 256 entries, and the JSON file up to 1 MiB. Invalid
files are skipped with a warning. Validate from the repository root before
restarting:

```sh
node -e 'require("./linux/model-store.js").read(process.argv[1])' "$PWD/catalog.json"
```
