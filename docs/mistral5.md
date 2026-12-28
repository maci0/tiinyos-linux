# Mistral 5 Nano on Tiiny Pocket Lab

Running `mistralai/NemoChonk-Nano-95B-A7B-Preview` (`95.19B` total, `5.954B` active matmuls, `1,048,576` context) at **`17.2–25.3 tok/s`** (`100%` NPU DDR-resident, zero PCIe weight streaming) on a stock Tiiny Pocket Lab (`LQ50-48GB` + `Cix Sky1`). Exporter, runtime, and ARMv9 NEON kernel live in [linux/mistral5/](../linux/mistral5/).

## Run on a Stock Tiiny Pocket Lab

No TiinyOS Linux install is required — the compiled bundle runs directly on a stock Pocket Lab over SSH from macOS, Windows, or Linux.

### 1. Export the Roofline v3 Bundle (Linux x86_64 Build Host or Cloud VM)

Requires Python 3.12, `uv`, [`tiiny-export`](https://github.com/Tiiny-AI/tiiny-export) (`0.2.0+`, verified at `cfd57e3`), ~`16 GiB` RAM (`--pack-jobs 1`), and ~`140 GiB` disk (~`55 GB` native MXFP4 checkpoint + compile cache + `~53 GB` output).

```sh
git clone https://github.com/Tiiny-AI/tiiny-export && cd tiiny-export
uv sync --extra cpu --extra env && source .venv/bin/activate
cd .. && git clone https://github.com/maci0/tiinyos-linux

# Download base checkpoint (~55 GB, native MXFP4) and DFlash2 drafter (~1.1 GB)
hf download mistralai/NemoChonk-Nano-95B-A7B-Preview --local-dir ./ckpt-m5
hf download TensorFold/NemoChonk-Nano-95B-A7B-DFlash2 --local-dir ./ckpt-dflash2

# Compile Roofline v3 bundle (~53 GB output; omit --mtp to save ~1.8 GB / 3 min)
PYTHONPATH=tiinyos-linux/linux python -m mistral5.export \
  ./ckpt-m5 ./pkg_v3 --dflash2 ./ckpt-dflash2 --mtp --jobs 2 --pack-jobs 1
```

To parallelize across multiple build machines, export subsets with `--segments` (`seg_0`, `seg_1`, `seg_2`, `seg_3`, `seg_4`, `seg_tail`, `dflash2`, `mtp`) and merge the output directories before regenerating `artifacts.json`/`config.json` (or run one final pass without `--segments` to assemble the manifest).

### 2. Set Up the Stock Pocket Lab

1. **Unload any Store model** (`tiiny unload` or via the Tiiny app) so all `47.875 GiB` of NPU DDR is free.
2. **Enable SSH** with the official CLI (`tiiny ssh enable`; see the [Tiiny SSH guide](https://dev.tiiny.ai/#/api-reference-ssh)) and connect over LAN (`ssh -p 3588 tiiny@<pocket-ip>`) or the USB proxy (`ssh -p 60022 tiiny@127.0.0.1`).
3. **Create a Python 3.12 venv on `/data`** (stock Debian 12 ships Python 3.11; `tiiny-runtime-base` requires 3.12–3.14 and talks directly to `/dev/houmo*` via Linux `ioctl` with no `LD_LIBRARY_PATH` needed):

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
~/.local/bin/uv venv --python 3.12 /data/mistral5/.venv
~/.local/bin/uv pip install --python /data/mistral5/.venv/bin/python \
  tiiny-runtime-base numpy safetensors tiktoken \
  --extra-index-url https://download.pytorch.org/whl/cpu torch
```

### 3. Copy the Bundle and Run

Copy `./pkg_v3` to `/data/mistral5/pkg_v3` on the Pocket Lab (`rsync -aP -e "ssh -p 3588" ./pkg_v3/ tiiny@<pocket-ip>:/data/mistral5/pkg_v3/`). On first launch, `run.py` automatically compiles `mxfp4_moe.c` with stock `/usr/bin/gcc` (`-march=armv9-a+fp16+dotprod+i8mm`) and locks the XH2A NPU to `1400 MHz` via `/data/houmo-sdk/tools/hm_smi/hm_smi`.

```sh
# Default: Adaptive DFlash2 (auto {3,7} verify), full 1M context (45.70 GiB NPU DDR)
/data/mistral5/.venv/bin/python /data/mistral5/pkg_v3/run.py \
  --model-dir /data/mistral5/pkg_v3 --context 1048576 --max-tokens 256 \
  "Write a Python function to compute the nth Fibonacci number iteratively."

# Direct answer (skip <think> preamble), interactive session keeping weights loaded in NPU DDR
/data/mistral5/.venv/bin/python /data/mistral5/pkg_v3/run.py \
  --model-dir /data/mistral5/pkg_v3 --no-think --max-tokens 256 --lines

# Other modes: --no-dflash2 (plain T=1), --mtp (native MTP), --verify-width 3|7|auto
```

## Hardware Memory Topology

Verified on-device via `/proc/meminfo`, `/sys/bus/pci`, `lscpu`, and `hm_smi -a -vvv`:

- **Total system RAM (`80 GB`, non-unified)**: split across PCIe Gen4 ×4 (`16.0 GT/s × 4`, ~`6–7 GB/s` usable).
- **Discrete NPU (`0001:91:00.0`, PCI `1f6b:0c00`, Houmo XH2A `LQ50-48GB`)**: `3 × 16 GB` (`48 GB` raw, `49,024 MB` / `47.875 GiB` usable), 192-bit LPDDR5X (`24 B/transfer`), 2 IPU cores SKU-capped at `1400 MHz` (`1700 MHz` rejected by firmware).
- **Host ARM64 SoC (`Cix Sky1`)**: `32 GB` (`32,560,856 kB` / `31.05 GiB` usable), 128-bit LPDDR5X, 8× Cortex-A720 (4 cpufreq domains `policy0/5/7/9`, `2.20–2.60 GHz`) + 4× Cortex-A520 (`1.80 GHz`).

Measured sustained on-chip GEMV ceilings (`LQ50-48GB` at `1400 MHz`, `[262144 × 3072]` `lm_head`):
- **NPU W8A8**: `127.2 GB/s` peak (`126.3 GB/s` sustained; `843.3 MB` in `6.63 ms`).
- **NPU W4A8 SSFP4**: `101.5 GB/s` peak with 2-way split (`2 × [131072 × 3072]`, `4.244 ms` min / `4.343 ms` p50 vs `4.626 ms` monolithic and `4.674 ms` 4-way split).
- **Host CPU MXFP4 (`8` Cortex-A720 big cores)**: `37.5 GB/s` peak (`0.903 ms` min / `0.924 ms` p50 for 10 active experts = `33.97 MB`).

## Active Weight Size, Shapes, and 80 GB Placement

`6.76B` active params = **`5.954B` active matmuls** + `0.805B` `tok_embeddings` (`6 KB` single-row lookup/token).

| Component | Count | Matrix Shapes (`out × in`) | Active Params | Raw 4-bit (`0.500 B/p`) | Houmo SSFP4 (`0.547 B/p`) | W8A8 (`1.047 B/p`) |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| GDP mixers | 32 | `18560×3072` (fused QKV+gate+decay+beta), `3072×1536` + conv | 1,974.5M | 987.3 MB | 1,080.5 MB | 2,067.7 MB |
| MoE routed (`10/512`) | 28 | `10 × (4096×768 + 768×4096)` | 1,761.6M | 880.8 MB | 964.0 MB | 1,844.8 MB |
| `lm_head` (`HeadSplit2`) | 1 | `2 × (131072×3072)` | 805.3M | 402.7 MB | 440.7 MB | 843.3 MB |
| MoE shared | 28 | `4096×3072`, `3072×4096` | 704.6M | 352.3 MB | 385.6 MB | 737.9 MB |
| Dense FFN | 4 | `12288×3072`, `3072×12288` | 302.0M | 151.0 MB | 165.2 MB | 316.2 MB |
| DSA + Indexer | 8 | `4608×3072`, `3072×4096`, `644×3072` | 229.7M | 114.9 MB | 125.7 MB | 240.6 MB |
| MoE router + latent | 28 | `1280×3072`, `3072×768` | 176.2M | 88.1 MB | 96.4 MB | 184.5 MB |
| **Total active matmuls** | **40 blocks** | — | **5,953.9M** | **2,977.0 MB** | **3,258.3 MB** | **6,235.0 MB** |

Additional per-token state traffic: `32×` GDP `s` (`[24, 128, 64]` fp16) + `h` (`[1, 3, 16896]` fp16) R/W = **`31.7 MB/tok`**; `8×` INT8 `KVCache(2048)` up to **`8.9 MB/tok`** at `pos = 2048`.

Because the full model (`~50.0 GiB` with group-32 scales, W8A8 sensitive layers, and FP16 embeddings) exceeds `47.875 GiB` NPU DDR, Roofline v3 splits weights across both memory pools with **zero PCIe weight streaming**:

- **NPU DDR (`45.25 GiB` plain / `45.70 GiB` DFlash2 / `46.96 GiB` MTP, 100% resident)**: 5 balanced super-graphs (`seg_0`..`seg_4`) + `seg_tail` holding `26/28` MoE layers (`W4A8` SSFP4 `clamped_relu2(16.0)` LUT), `W4A8` fused GDP / Dense FFN / shared / `HeadSplit2` / DFlash2, and `W8A8` DSA / router / latent (`2,967 MB` W4 + `425 MB` W8 active/token).
- **Host RAM (`4.80 GiB` weights + `128 MiB` DFlash2 codebooks + up to `5.20 GiB` 1M-ctx cache)**: `3.19 GiB` native packed OCP MXFP4 routed experts for blocks 36–37 (`66.8 MB` active/token) + `1.61 GiB` FP16 `tok_embeddings`, plus INT8 per-128-block KV + Lightning Indexer caches.
- **Shortcut-MoE overlap**: blocks 36–37 run on `7` dedicated Cortex-A720 big cores (`{11, 9, 10, 5, 6, 7, 8}`) concurrently with `cpu0`-pinned NPU `b36_body`/`b37_body`, and `cpu0` (2.6 GHz) joins the lock-free work-stealing queue as worker #8 the instant `model.run()` returns (`~139 GB/s` combined W4+MXFP4 during overlap).

## XH2A Silicon & Compiler Findings (Roofline v3)

Measured via isolated on-chip ablations on `LQ50-48GB` at `1400 MHz`:

1. **Odd-vs-Even `T` MoE Sharding Cliff**: `hmcc` token-shards even `T` (`2, 4, 6, 8`) across the 2 IPU cores into a slower `moe_loop`, while odd `T` (`1, 3, 7`) replicates `TopK` and weight-shards `moe_loop` across both cores (bit-exact `cos = 1.000000`, `max_diff = 0.0`):
   - Isolated 512-expert MoE layer: `T=1: 0.748 ms`, `T=2: 1.184 ms`, **`T=3: 0.752 ms distinct / 0.667 ms 50%-shared` (1.47× faster than `T=2`, 1.93× faster than `T=4`)**, `T=4: 1.570 ms`, `T=6: 2.723 ms`, **`T=7: 1.304 ms distinct / 0.934 ms 50%-shared` (2.55× faster than `T=8` at `3.323 ms`)**.
   - Full 40-layer forward pass: `T=1: 55.35 ms`, **`T=3: 63.97 ms` (`60.44 ms` min — only `+8.6 ms` for `3×` tokens!)**, **`T=7: 86.60 ms` min** (vs `~198 ms` for v2 `T=8`).
2. **Fused W4 GDP (`gdp_v3_o3_fusedw4`)**: merging `w_decay`/`w_beta` into `wqkv_gate_db [18560, 3072]` W4 (`cos = 0.999943`), contiguous `(1, 3, 16896)` `qkv_hist`, hardware LUT `silu`/`sigmoid`/`softplus`, pre-baked `WideRead`/`WideWrite` & `-exp(A_log)`, and native `RMSNorm(64)` cuts per-layer GDP barriers from `160 -> 128` (`0.613 ms` min / `0.692 ms` p50). `o_norm.weight` (`[-0.367, +9.375]`) stays post-norm to preserve accuracy.
3. **Per-Segment Zero-Weight On-Device GDP Commit**: 6 zero-weight `DynamicSlice` graphs (`seg_0..4_commit_w{3,7}` + `tail_commit_w{3,7}`, `weights.bin = 0 B`) replace `67.6 ms` CPU de-tiling with **`3.57 ms` (`3.09 ms` min)** on-device commit (**19× faster**; a single 32-layer graph was slower at `7.27 ms`).
4. **Zero-Extra-DDR 128K Draft Head + 8-Big-Core NEON Viterbi Selector**: NPU RVV `TopK(32)` over 64K vocab took `15.09 ms`. Sharing `HeadSplit2.h0` (`0..131071`, `0 B` extra NPU DDR) outputs raw FP16 logits (`5.21 ms` incl. PCIe D2H) into parallel ARMv9 NEON `dflash2_select_viterbi_fp16` (`0.53–0.64 ms`, exact `CandidateSelector` Viterbi DP matching PyTorch).
5. **Zero-GIL C Async Pool + Delayed DVFS Pre-Wake**: persistent `mxfp4_moe.c` pool (`uclamp_min=1024`), `mxfp4_prewake_delayed` waking big cores right before `seg_4` completes (`stay_hot_us=2500` across `b36_fin`), multi-token MXFP4 expert deduplication (`matvec_mxfp4_q8_batch`, `max_abs_diff = 0.0`), and inline `15 us` NEON `dsa_quant_packed_fp16` for `T=1`.

## Theoretical Bandwidth Ceiling vs. Measured Speed

| Regime | Bandwidth / Constraint | Ideal 4-bit (`2,977 MB`) | Real SSFP4 + State (`3,290 MB`) |
| --- | ---: | ---: | ---: |
| 192-bit LPDDR5X-8533 (raw pin spec) | 204.8 GB/s | 14.54 ms (68.8 tok/s) | 16.06 ms (62.3 tok/s) |
| 192-bit LPDDR5X-7500 (raw pin spec) | 180.0 GB/s | 16.54 ms (60.5 tok/s) | 18.28 ms (54.7 tok/s) |
| 192-bit LPDDR5X-6400 (raw pin spec) | 153.6 GB/s | 19.38 ms (51.6 tok/s) | 21.42 ms (46.7 tok/s) |
| Measured XH2A `1400 MHz` W8A8 peak | 127.2 GB/s | 23.40 ms (42.7 tok/s) | 25.86 ms (38.7 tok/s) |
| Measured XH2A `1400 MHz` W4A8 peak (`HeadSplit2`) | 101.5 GB/s | — | 32.41 ms (30.9 tok/s) |
| v3 Pareto mixed (`2,967 MB` W4 + `457 MB` W8+state, GEMV-only) | 101.5 / 126.3 GB/s | — | 32.85 ms (30.4 tok/s) |
| + Non-GEMV op floor (`~12–14 ms`) | 96 GDR scans, 32 conv, 26 TopK, 8 FA, launches | — | ~45–47 ms (~21.3–22.2 tok/s) |
| **Measured v3 Plain `T=1` (`2K`-ctx)** | **100% DDR-resident** | — | **55.35 ms p50 / 52.61 ms min (18.07–19.01 tok/s)** |
| **Measured v3 Adaptive DFlash2 (`auto` `{3,7}`)** | **Default fastest mode (`+0.45 GiB` DDR)** | — | **39.56–58.16 ms eff. (17.19–25.28 tok/s)** |

## Live On-Device Benchmarks (`/data/mistral5/pkg_v3`)

All measurements on Pocket Lab (`LQ50-48GB` at `1400 MHz`, `format_version: 3`, 61 graphs, 100% DDR-resident):

| Mode | NPU DDR | Latency / Token | Throughput | Notes |
| --- | ---: | ---: | ---: | --- |
| **Adaptive DFlash2 (`auto` `{3,7}`, default)** | 45.70 GiB | 39.56–58.16 ms eff. | **17.19–25.28 tok/s** | Beats Plain `T=1` on **10/10** direct & thinking prompts (`1.02×–1.47×`); up to **`2.2×` faster** than v2 DFlash2 (`11.4–12.2 tok/s`) |
| **Native MTP (`--mtp`, `T=3` verify)** | 46.96 GiB | 51.08–53.66 ms eff. | **18.64–19.58 tok/s** | `2.32×` faster than v2 MTP (`8.43 tok/s`); 100% DDR-resident (`mean_accept = 1.70–1.76`) |
| **Plain `T=1` (`--no-dflash2`, `2K`-ctx)** | 45.25 GiB | 55.35 ms p50 / 52.61 ms min | **18.07 tok/s (19.01 peak)** | `seg_0..4: 43.9 ms`, `b36/b37+fin: 3.6 ms`, `tail_head: 7.0 ms` |
| **Plain `T=1` (`--no-dflash2`, `1M`-ctx)** | 45.25 GiB | 57.89 ms p50 / 54.79 ms min | **17.28 tok/s (18.25 peak)** | Full 1M-ctx INT8 KV + Indexer tracking active |
| **Sparse-DSA (`pos > 2048` to `1M`)** | 45.25 GiB (+0) | 91.92 ms p50 / 83.17 ms min | **10.88–12.02 tok/s** | Lazy switch verified `pos=2046->2054` (`459 ms` one-time graph load, `0 B` extra weight DDR) |

Per-workload Adaptive DFlash2 (`--verify-width auto`, `E_w / C_w` routing over `{3, 7}`) vs Plain `T=1` (`200` new tokens):

| Workload | Plain `T=1` (Direct) | DFlash2 `auto` (Direct) | Plain `T=1` (Thinking) | DFlash2 `auto` (Thinking) |
| --- | ---: | ---: | ---: | ---: |
| Python Fibonacci (`code_fib`) | 16.73 tok/s | **23.20 tok/s** (`1.39×`, `acc=2.24`) | 16.98 tok/s | **20.83 tok/s** (`1.23×`, `acc=1.97`) |
| JSON Capitals (`json_cap`) | 16.64–17.21 tok/s | **22.64–25.28 tok/s** (`1.36–1.47×`, `acc=2.11–2.37`) | 16.93 tok/s | **21.67 tok/s** (`1.28×`, `acc=1.97`) |
| Python Binary Search (`code_bs`) | 16.95 tok/s | **19.82 tok/s** (`1.17×`, `acc=1.81`) | 17.04 tok/s | **17.66 tok/s** (`1.04×`, `acc=1.58`) |
| Step-by-step Math (`math`) | 17.00 tok/s | **18.34 tok/s** (`1.08×`, `acc=1.69`) | 17.09 tok/s | **19.83 tok/s** (`1.16×`, `acc=1.84`) |
| Technical Prose (`prose`) | 16.81 tok/s | **17.19 tok/s** (`1.02×`, `acc=1.57`) | 16.90 tok/s | **23.02 tok/s** (`1.36×`, `acc=2.21`) |
