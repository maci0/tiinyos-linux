# Mistral 5 Nano on Tiiny Pocket Lab

Hardware topology, weight/shape breakdown, memory-bandwidth roofline, and measured performance for `mistralai/NemoChonk-Nano-95B-A7B-Preview` (`95.19B` total, `5.954B` active matmul params, `1,048,576` max context) in [linux/mistral5/](../linux/mistral5/).

## Hardware Memory Topology

Verified on-device via `/proc/meminfo`, `/sys/bus/pci`, `lscpu`, and `hm_smi -a -vvv`:

- **Total system RAM (`80 GB`, non-unified)**: physically split across PCIe Gen4 ×4 (`16.0 GT/s × 4`, ~`6–7 GB/s` usable).
- **Discrete NPU (`0001:91:00.0`, PCI `1f6b:0c00`, Houmo XH2A `LQ50-48GB`)**: `3 × 16 GB` (`48 GB` raw, `49,024 MB` / `47.875 GiB` usable), 192-bit LPDDR5X bus (`24 B/transfer`), 2 IPU cores SKU-capped at `1400 MHz` (`1700 MHz` rejected by firmware).
- **Host ARM64 SoC (`Cix Sky1`)**: `32 GB` (`32,560,856 kB` / `31.05 GiB` usable), 128-bit LPDDR5X, 8× Cortex-A720 (4 cpufreq domains `policy0/5/7/9`, `2.20–2.60 GHz`) + 4× Cortex-A520 (`1.80 GHz`).

Measured sustained on-chip GEMV ceilings (`LQ50-48GB` at `1400 MHz`, isolated `[262144 × 3072]` `lm_head`):
- **NPU W8A8**: `127.2 GB/s` peak (`126.3 GB/s` sustained; `843.3 MB` in `6.63 ms`).
- **NPU W4A8 SSFP4**: `95.8 GB/s` peak (`440.7 MB` in `4.60 ms`; capped by 4-bit nibble unpack + group-32 dequant).
- **Host CPU MXFP4 (`7` Cortex-A720 big cores)**: `33.6 GB/s` peak (`1.012 ms` min for 10 active experts = `33.97 MB`).

## Active Weight Size, Shapes, and 80 GB Placement

The `6.76B` active parameters comprise **`5.954B` active matmul parameters** plus `0.805B` `tok_embeddings` (`6 KB` single-row lookup per token).

| Component | Count | Matrix Shapes (`out × in`) | Active Params | Raw 4-bit (`0.500 B/p`) | Houmo SSFP4 (`0.547 B/p`) | W8A8 (`1.047 B/p`) |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| GDP mixers | 32 | `18432×3072`, `96×3072`, `3072×1536` + conv | 1,974.5M | 987.3 MB | 1,080.5 MB | 2,067.7 MB |
| MoE routed (`10/512`) | 28 | `10 × (4096×768 + 768×4096)` | 1,761.6M | 880.8 MB | 964.0 MB | 1,844.8 MB |
| `lm_head` | 1 | `262144×3072` | 805.3M | 402.7 MB | 440.7 MB | 843.3 MB |
| MoE shared | 28 | `4096×3072`, `3072×4096` | 704.6M | 352.3 MB | 385.6 MB | 737.9 MB |
| Dense FFN | 4 | `12288×3072`, `3072×12288` | 302.0M | 151.0 MB | 165.2 MB | 316.2 MB |
| DSA + Indexer | 8 | `4608×3072`, `3072×4096`, `644×3072` | 229.7M | 114.9 MB | 125.7 MB | 240.6 MB |
| MoE router + latent | 28 | `1280×3072`, `3072×768` | 176.2M | 88.1 MB | 96.4 MB | 184.5 MB |
| **Total active matmuls** | **40 blocks** | — | **5,953.9M** | **2,977.0 MB** | **3,258.3 MB** | **6,235.0 MB** |

Additional per-token state traffic: `32×` GDP `s` (`[24, 128, 64]` fp16) + `h` (`[16896, 3]` fp16) R/W = **`31.7 MB/tok`**; `8×` INT8 `KVCache(2048)` up to **`8.9 MB/tok`** at `pos = 2048`.

Because the full model (`~50.2 GiB` / `~53.9 GB` with group-32 scales, W8A8 sensitive layers, and FP16 embeddings) exceeds `47.875 GiB` NPU DDR, weights split across both memory pools with **zero PCIe weight streaming**:

- **NPU DDR (`45.41 GiB` plain / `45.85 GiB` DFlash2 / `47.12 GiB` MTP, 100% resident)**: 7 super-graphs (`seg_0a`..`seg_3`) + `seg_tail` holding `26/28` MoE layers (`W4A8` SSFP4 `clamped_relu2(16.0)` LUT), `W4A8` GDP/shared/`lm_head`/DFlash2, and `W8A8` DSA/dense/router/latent (`2,802.0 MB` W4 + `741.3 MB` W8 active per token).
- **Host RAM (`4.80 GiB` weights + up to `5.20 GiB` 1M-ctx cache)**: `3.19 GiB` native packed OCP MXFP4 routed experts for blocks 36–37 (`66.8 MB` active per token) + `1.61 GiB` contiguous FP16 `tok_embeddings`, plus INT8 per-128-block KV + Lightning Indexer caches.
- **Shortcut-MoE overlap**: blocks 36 and 37 execute on `7` Cortex-A720 big cores (`{11, 9, 10, 5, 6, 7, 8}`) concurrently with `cpu0`-pinned NPU `b36_body`/`b37_body` (`~0.95 ms`), combining NPU + Host LPDDR5X buses (`~129.4 GB/s` W4 combined during overlap). Spilling more layers to host RAM serializes behind the `33.6 GB/s` CPU bus.

## Theoretical Bandwidth Ceiling vs. Measured `T=1` Speed

Plain `T=1` decode before speculative decoding:

| Regime | Bandwidth / Constraint | Ideal 4-bit (`2,977 MB`) | Real SSFP4 + State (`3,290 MB`) |
| --- | ---: | ---: | ---: |
| 192-bit LPDDR5X-8533 (raw pin spec) | 204.8 GB/s | 14.54 ms (68.8 tok/s) | 16.06 ms (62.3 tok/s) |
| 192-bit LPDDR5X-7500 (raw pin spec) | 180.0 GB/s | 16.54 ms (60.5 tok/s) | 18.28 ms (54.7 tok/s) |
| 192-bit LPDDR5X-6400 (raw pin spec) | 153.6 GB/s | 19.38 ms (51.6 tok/s) | 21.42 ms (46.7 tok/s) |
| Measured XH2A `1400 MHz` W8A8 peak | 127.2 GB/s | 23.40 ms (42.7 tok/s) | 25.86 ms (38.7 tok/s) |
| Measured XH2A `1400 MHz` W4A8 peak (GEMV+state) | 95.8 GB/s | — | 34.26 ms (29.2 tok/s) |
| Pareto mixed (`2,802 MB` W4 + `773 MB` W8+state, GEMV-only) | 95.8 / 126.3 GB/s | — | 35.37 ms (28.3 tok/s) |
| + Non-GEMV op floor (`~11.5–13 ms`) | 96 GDR scans, 32 conv, 26 TopK, 8 FA, launches | — | ~46.9–48.5 ms (~20.6–21.3 tok/s) |
| **Measured live runtime ([run.py](../linux/mistral5/run.py))** | **Full 1M-ctx, 100% DDR-resident** | — | **57.6 ms p50 / 54.05 ms min (17.1–18.5 tok/s)** |

Why real `T=1` speed sits at `~17.1–18.5 tok/s` (`~85–90%` of the practical `~21 tok/s` XH2A silicon floor):
1. **DRAM efficiency + `1400 MHz` SKU lock**: LPDDR5X refresh/precharge/ECC plus `1400/1700 MHz` (`82.4%`) caps isolated W8A8 GEMV at `127.2 GB/s` (`82.8%` of `153.6 GB/s`).
2. **W4 unpack limit**: XH2A's 4-bit SSFP4 unpack path caps isolated `[262144 × 3072]` GEMV at `95.8 GB/s`, and group-32 scales add `9.4%` bytes (`0.547` vs `0.500 B/p`).
3. **Pareto W8A8 cost is minimal (`+1.11 ms`)**: keeping DSA, dense FFN, and MoE routers/latents in W8A8 runs at `126.3 GB/s` instead of `95.8 GB/s`, trading `<1 tok/s` for higher attention and routing accuracy.
4. **Shape & non-GEMV ops**: `1.76B` active MoE weights split into `560` narrow `[4096×768]`/`[768×4096]` dynamic expert GEMVs (`~65–75 GB/s` vs `lm_head`'s `95.8 GB/s`), alongside `96` sequential Householder GDR scans across 32 GDP layers, `b36`/`b37` overlap/bridge tail (`~1.5–2 ms`), and 11 graph launches.

## Runtime Optimizations and Live Benchmarks

Key optimizations in [mxfp4_moe.c](../linux/mistral5/mxfp4_moe.c) and [run.py](../linux/mistral5/run.py):
- Zero-oversubscription persistent `pthread` pool pinned to `7` Cortex-A720 big cores (`cpu0` reserved at `2.6 GHz` for `AsyncNpuWorker` + PCIe IRQs), eliminating PyTorch `libgomp` contention.
- Unprivileged `uclamp_min=1024` (`sched_setattr`) + `200 us` `mxfp4_prewake()` before `seg_3` (`5.1 ms < 10 ms` `schedutil/rate_limit_us`) keeping all 4 big-core cpufreq domains at `2.2–2.6 GHz`.
- Activation de-interleaving (`quant_block32`) eliminating `vzipq_s8` from the inner NEON `vqtbl1q_s8 + vdotq_s32` loop, branchless `e8m0_to_f32`, fused W1 `clamped_relu2` + Q8 quantization, and barrier-free per-expert atomic work-stealing (`cos = 1.0000000` vs FP32 ref).
- Pre-converted FP16 `tok_embeddings` (`0.989 ms -> 0.016 ms`), shared `valid` `DeviceTensor`, GDP ping-pong `DeviceTensor`s (`0.13 ms`), and NEON `dsa_quant_packed_fp16` (`max_abs_diff = 0.000000`) overlapped with `tail_head` (`0.14 ms` 1M-ctx tracking overhead).

Measured on-device results (`/data/mistral5/pkg_v2`):

| Mode | NPU DDR | Latency / Token | Throughput | Notes |
| --- | ---: | ---: | ---: | --- |
| **Plain `T=1` (1M-ctx default)** | 45.41 GiB | 57.96 ms p50 / 58.54 ms mean (54.05 ms min) | **17.08–17.25 tok/s (18.50 peak)** | Default fastest mode; `0.14 ms` 1M-ctx tracking overhead |
| **Plain `T=1` (`2K`-ctx)** | 45.41 GiB | 57.57 ms p50 / 58.39 ms mean (54.59 ms min) | **17.13–17.37 tok/s (18.32 peak)** | — |
| **Sparse-DSA (`pos > 2048`)** | 45.41 GiB (+0) | 90.8–95.5 ms steady | **~10.8 tok/s** | Lazy switch verified `pos=2047->2054`; needle at `900,123/1,048,576` found in `256.9 ms` |
| **DFlash2 (`--dflash2`, `T=8`)** | 45.85 GiB | 81.89–87.49 ms eff. | **11.43–12.21 tok/s** | `mean_accept=2.48–2.90 tok/rd` (up to `6/8`); `T=8` 512-expert MoE expansion (`~138 ms`) + 32-layer tiled `h`/`s` commit (`67.6 ms`) exceeds plain `T=1` below `~3.8 tok/rd` |
| **Native MTP (`--mtp`)** | 47.12 GiB | 118.61 ms eff. | **8.43 tok/s** | 3-token drafter (`mean_accept=1.95–2.17 tok/rd`), 100% DDR-resident |
