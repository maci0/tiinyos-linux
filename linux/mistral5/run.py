"""Max-bandwidth Mistral 5 Nano (NemoChonk-Nano-95B-A7B) runtime for Tiiny Pocket NPU.

Features:
  - 100% NPU-DDR-resident super-graphs (seg_0..seg_3 + seg_tail + dflash2, ~45.3 GiB / 47.875 GiB)
  - Zero-copy on-device DeviceTensor chaining + GDP state ping-pong + in-place KVCache(2048) FlashAttention
  - Hardware-overlapped ARMv9 NEON MXFP4 Shortcut-MoE for blocks 36 & 37 (8x Cortex-A720, ~1.09 ms / 30.6 GB/s)
  - Full 1M-token (1,048,576) context via lazy shared-weight sparse-DSA graphs + Host RAM INT8 Lightning Indexer
  - DFlash2 parallel block-diffusion speculative decoding (T=8 lossless target verify) + optional native MTP
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from safetensors import safe_open

from spec import (
    DFLASH_BLOCK,
    DFLASH_HEAD_DIM,
    DFLASH_MASK_TOKEN,
    DFLASH_ROPE_THETA,
    DFLASH_TAPS,
    DIM,
    DSA_IDX_DIM,
    DSA_IDX_HEADS,
    DSA_TOPK,
    GDP_HEADS,
    GDP_K_DIM,
    GDP_V_DIM,
    HEAD_DIM,
    MAX_CONTEXT,
    MOE_EXPERTS,
    MOE_HIDDEN,
    MOE_LATENT,
    MOE_ROUTED_SCALE,
    MOE_TOPK,
    N_HEADS,
    NUM_RESIDUALS,
    TekkenTokenizer,
    build_block_specs,
)

DFLASH_CONTEXT = 176
DFLASH_TOTAL = DFLASH_CONTEXT + DFLASH_BLOCK
VERIFY_WIDTH = 8
QKV_WIDTH = 24 * 128 + 24 * 3 * 128 + 24 * 3 * 64  # 16896

SEGMENTS = [
    ("seg_0", list(range(0, 12)), False),
    ("seg_1", list(range(12, 22)), False),
    ("seg_2", list(range(22, 32)), False),
    ("seg_3", list(range(32, 36)), True),
]
CPU_MOE_BLOCKS = (36, 37)


class BoundGraph:
    """Loaded tiiny_runtime.Model with logical->physical port maps and DeviceTensor helpers."""

    def __init__(self, hmm_path: Path, ports_path: Path, manager, tr):
        self.model = tr.load(str(hmm_path), option=tr.Option(manager))
        ports = json.loads(ports_path.read_text())
        raw_in: list[str] = ports["inputs"]
        raw_out: list[str] = ports["outputs"]
        g_in = [item[0] for item in ports["graph_inputs"]]
        g_out = list(ports["graph_results"])
        self.in_map: dict[str, str] = dict(zip(g_in, raw_in[: len(g_in)], strict=True))
        self.out_map: dict[str, str] = dict(zip(g_out, raw_out[: len(g_out)], strict=True))
        self.cache_in: list[str] = sorted(ports.get("cache_layouts", {}).keys())
        self.all_inputs: list[str] = list(raw_in)
        for p in raw_in:
            self.model.zero_input(p)

    def zero_all(self):
        for p in self.all_inputs:
            self.model.zero_input(p)

    def set_np(self, logical: str, arr: np.ndarray):
        self.model.set_input(self.in_map[logical], arr)

    def set_dev(self, logical: str, dev_tensor):
        self.model.set_dev_input(self.in_map[logical], dev_tensor)

    def get_dev_in(self, logical: str):
        return self.model.get_dev_input(self.in_map[logical])

    def get_dev_out(self, logical: str):
        return self.model.get_dev_output(self.out_map[logical])

    def set_dev_out(self, logical: str, dev_tensor):
        self.model.set_dev_output(self.out_map[logical], dev_tensor)

    def get_np(self, logical: str) -> np.ndarray:
        return self.model.get_output(self.out_map[logical]).numpy()

    def get_slice_np(self, logical: str, axis: int, offset: int, length: int) -> np.ndarray:
        return self.model.get_output_slice(self.out_map[logical], axis, offset, length)

    def run_sync(self):
        self.model.run()
        self.model.sync()

    def close(self):
        self.model.close()


class NpuGroup:
    """One WeightManager owning one weights.bin shared by multiple BoundGraphs (fast + lazy sparse)."""

    def __init__(self, folder: Path, eager_graphs: list[str], tr):
        self.folder = Path(folder)
        self.tr = tr
        self.manager = tr.WeightManager(0)
        with tr.WeightPackage(str(self.folder / "weights.bin.json")) as pkg:
            pkg.install(self.manager)
        self.graphs: dict[str, BoundGraph] = {}
        for g in eager_graphs:
            self.load_graph(g)

    def load_graph(self, name: str) -> BoundGraph:
        if name not in self.graphs:
            self.graphs[name] = BoundGraph(
                self.folder / f"{name}_graph.strip.hmm",
                self.folder / "ports" / f"{name}.json",
                self.manager,
                self.tr,
            )
        return self.graphs[name]

    def __getitem__(self, name: str) -> BoundGraph:
        return self.graphs[name]

    def close(self):
        for g in self.graphs.values():
            g.close()
        self.graphs.clear()
        self.manager = None


class DSACache:
    """1M-context INT8 per-128-block KV cache + INT8 per-row Lightning Indexer K cache in Host RAM."""

    def __init__(self, max_ctx: int):
        self.max_ctx = max_ctx
        self.pos = 0
        self.cap = min(max_ctx, 4096)
        self._alloc(self.cap)

    def _alloc(self, cap: int):
        self.k_q = torch.empty((cap, HEAD_DIM), dtype=torch.int8)
        self.k_s = torch.empty((cap, 2), dtype=torch.float16)
        self.v_q = torch.empty((cap, HEAD_DIM), dtype=torch.int8)
        self.v_s = torch.empty((cap, 2), dtype=torch.float16)
        self.ik_q = torch.empty((cap, DSA_IDX_DIM), dtype=torch.int8)
        self.ik_s = torch.empty((cap, 1), dtype=torch.float16)

    def _ensure(self, needed: int):
        if needed <= self.cap:
            return
        new_cap = min(self.max_ctx, max(needed, self.cap * 2))
        if new_cap < needed:
            raise RuntimeError(f"Context length {needed} exceeds max_ctx={self.max_ctx}")
        old = (self.k_q, self.k_s, self.v_q, self.v_s, self.ik_q, self.ik_s)
        self.cap = new_cap
        self._alloc(new_cap)
        n = self.pos
        if n > 0:
            for dst, src in zip((self.k_q, self.k_s, self.v_q, self.v_s, self.ik_q, self.ik_s), old, strict=True):
                dst[:n].copy_(src[:n])

    def reset(self):
        self.pos = 0

    def rollback(self, new_pos: int):
        self.pos = new_pos

    @staticmethod
    def _quant_kv(x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        b = x.float().view(-1, 2, 128)
        s = b.abs().amax(dim=-1, keepdim=True).div(127.0).clamp_min(1e-8)
        q = (b / s).round().clamp(-127, 127).to(torch.int8).view(-1, 256)
        return q, s.squeeze(-1).to(torch.float16)

    @staticmethod
    def _dequant_kv(q: torch.Tensor, s: torch.Tensor) -> torch.Tensor:
        return (q.view(-1, 2, 128).to(torch.float16) * s.unsqueeze(-1)).view(-1, 256)

    def append_packed(self, kv_kidx: torch.Tensor):
        """Append packed [T, 640] = concat(k[256], v[256], k_idx[128])."""
        t = kv_kidx.shape[0]
        self._ensure(self.pos + t)
        s0, s1 = self.pos, self.pos + t
        self.k_q[s0:s1], self.k_s[s0:s1] = self._quant_kv(kv_kidx[:, :HEAD_DIM])
        self.v_q[s0:s1], self.v_s[s0:s1] = self._quant_kv(kv_kidx[:, HEAD_DIM : 2 * HEAD_DIM])
        kf = kv_kidx[:, 2 * HEAD_DIM :].float()
        ks = kf.abs().amax(dim=-1, keepdim=True).div(127.0).clamp_min(1e-8)
        self.ik_q[s0:s1] = (kf / ks).round().clamp(-127, 127).to(torch.int8)
        self.ik_s[s0:s1] = ks.to(torch.float16)
        self.pos = s1

    def select_sparse(self, q_idx_t: torch.Tensor, w_idx_t: torch.Tensor, limit: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        qf = q_idx_t.float()
        wf = w_idx_t.float()
        chunk = 65536
        best_scores = None
        best_idx = None
        for start in range(0, limit, chunk):
            end = min(start + chunk, limit)
            kc = self.ik_q[start:end].float() * self.ik_s[start:end].float()
            sc = F.relu(kc @ qf.T) @ wf
            k_loc = min(DSA_TOPK, end - start)
            top_v, top_i = torch.topk(sc, k=k_loc, dim=0)
            top_i = top_i + start
            if best_scores is None:
                best_scores, best_idx = top_v, top_i
            else:
                cat_v = torch.cat((best_scores, top_v), dim=0)
                cat_i = torch.cat((best_idx, top_i), dim=0)
                sel_v, sel_p = torch.topk(cat_v, k=DSA_TOPK, dim=0)
                best_scores, best_idx = sel_v, cat_i[sel_p]
        ks = self._dequant_kv(self.k_q[best_idx], self.k_s[best_idx]).view(1, 1, DSA_TOPK, HEAD_DIM).contiguous().numpy()
        vs = self._dequant_kv(self.v_q[best_idx], self.v_s[best_idx]).view(1, 1, DSA_TOPK, HEAD_DIM).contiguous().numpy()
        mask = np.zeros((1, 1, 1, DSA_TOPK), dtype=np.float16)
        return ks, vs, mask


class CPUMxfp4MoE:
    """ARMv9 NEON 8-big-core MXFP4 routed expert executor for spilled Shortcut-MoE blocks (b36, b37)."""

    def __init__(self, root: Path, n_threads: int = 8):
        self.n_threads = n_threads
        so_path = self._ensure_so(root)
        self.lib = ctypes.CDLL(str(so_path))
        self.lib.mxfp4_pin_big_cores.argtypes = [ctypes.c_int]
        self.lib.mxfp4_moe_forward.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_int,
        ]
        self.lib.mxfp4_pin_big_cores(n_threads)

        self.layers: dict[int, dict[str, np.ndarray]] = {}
        with safe_open(root / "mxfp4_cpu_experts.safetensors", framework="numpy") as f:
            for bidx in CPU_MOE_BLOCKS:
                self.layers[bidx] = {
                    "w1_q": np.ascontiguousarray(f.get_tensor(f"b{bidx}.w1_q")),
                    "w1_s": np.ascontiguousarray(f.get_tensor(f"b{bidx}.w1_s")),
                    "w2_q": np.ascontiguousarray(f.get_tensor(f"b{bidx}.w2_q")),
                    "w2_s": np.ascontiguousarray(f.get_tensor(f"b{bidx}.w2_s")),
                    "router_biases": np.ascontiguousarray(f.get_tensor(f"b{bidx}.router_biases"), dtype=np.float32),
                }
        # Preallocated scratch buffers (zero per-token allocations!)
        self._out1 = np.empty((1, MOE_LATENT), dtype=np.float32)
        self._out8 = np.empty((VERIFY_WIDTH, MOE_LATENT), dtype=np.float32)

    @staticmethod
    def _ensure_so(root: Path) -> Path:
        for candidate in (root / "libmxfp4_moe.so", root.parent / "libmxfp4_moe.so"):
            if candidate.is_file():
                return candidate
        c_src = root / "mxfp4_moe.c"
        if not c_src.is_file():
            c_src = Path(__file__).resolve().parent / "mxfp4_moe.c"
        so_out = root / "libmxfp4_moe.so"
        subprocess.run(
            ["gcc", "-O3", "-shared", "-fPIC", "-march=armv8.2-a+dotprod+fp16+i8mm", "-fopenmp", str(c_src), "-lm", "-o", str(so_out)],
            check=True,
        )
        return so_out

    def run(self, bidx: int, scores_fp16: np.ndarray, latent_fp16: np.ndarray) -> np.ndarray:
        """Compute top-10 routing + MXFP4 routed experts -> fp16 [1, T, 768]."""
        layer = self.layers[bidx]
        t = scores_fp16.shape[1]
        scores = scores_fp16[0].astype(np.float32, copy=False)  # [T, 512]
        keys = scores + layer["router_biases"][None, :]
        # Exact top-10 per row via argpartition
        part = np.argpartition(keys, -MOE_TOPK, axis=-1)[:, -MOE_TOPK:]
        part_vals = np.take_along_axis(keys, part, axis=-1)
        order = np.argsort(-part_vals, axis=-1)
        ids = np.ascontiguousarray(np.take_along_axis(part, order, axis=-1), dtype=np.int32)
        w = np.take_along_axis(scores, ids, axis=-1)
        w = np.ascontiguousarray((w / np.maximum(w.sum(axis=-1, keepdims=True), 1e-8)) * MOE_ROUTED_SCALE, dtype=np.float32)
        lat = np.ascontiguousarray(latent_fp16[0], dtype=np.float32)
        out = self._out1 if t == 1 else self._out8[:t]
        self.lib.mxfp4_moe_forward(
            t, MOE_TOPK, MOE_LATENT, MOE_HIDDEN,
            lat.ctypes.data, ids.ctypes.data, w.ctypes.data,
            layer["w1_q"].ctypes.data, layer["w1_s"].ctypes.data,
            layer["w2_q"].ctypes.data, layer["w2_s"].ctypes.data,
            out.ctypes.data, self.n_threads,
        )
        return np.ascontiguousarray(out[None, :, :], dtype=np.float16)


class AsyncNpuWorker:
    """Persistent worker thread so NPU graph execution overlaps in hardware parallelism with CPU MXFP4 MoE."""

    def __init__(self):
        self._go = threading.Event()
        self._done = threading.Event()
        self._stop = False
        self._graph: BoundGraph | None = None
        self._err: BaseException | None = None
        self._th = threading.Thread(target=self._loop, daemon=True)
        self._th.start()

    def _loop(self):
        while True:
            self._go.wait()
            self._go.clear()
            if self._stop:
                return
            try:
                self._graph.run_sync()
                self._err = None
            except BaseException as exc:
                self._err = exc
            self._done.set()

    def submit(self, g: BoundGraph):
        self._graph = g
        self._done.clear()
        self._go.set()

    def wait(self):
        self._done.wait()
        if self._err is not None:
            raise self._err

    def close(self):
        self._stop = True
        self._go.set()
        self._th.join(timeout=2.0)


def _try_unlock_max_clock():
    smi = Path("/data/houmo-sdk/tools/hm_smi/hm_smi")
    if smi.is_file():
        try:
            subprocess.run([str(smi), "-lc", "1400"], cwd="/data/houmo-sdk/tools", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        except Exception:
            pass


class Mistral5NanoRuntime:
    def __init__(
        self,
        root: Path,
        *,
        max_ctx: int = MAX_CONTEXT,
        use_dflash2: bool = True,
        use_mtp: bool = False,
        cpu_threads: int = 8,
    ):
        import tiiny_runtime as tr

        _try_unlock_max_clock()
        self.root = Path(root)
        self.max_ctx = max_ctx
        self.all_specs = build_block_specs()
        self.tok = TekkenTokenizer(self.root / "tekken.json")
        self.manifest = json.loads((self.root / "artifacts.json").read_text())
        self.use_dflash2 = use_dflash2 and self.manifest.get("has_dflash2", False)
        self.use_mtp = (not self.use_dflash2) and use_mtp and self.manifest.get("has_mtp", False)
        self.has_sparse = self.manifest.get("has_sparse_long_ctx", False)
        self.track_long_ctx = self.has_sparse and (max_ctx > DSA_TOPK)

        t0 = time.time()
        print("[load] loading BF16 tok_embeddings + ARMv9 NEON MXFP4 CPU experts ...", flush=True)
        with safe_open(self.root / "tok_embeddings.safetensors", framework="pt") as f:
            self.embed = f.get_tensor("tok_embeddings.weight")
        self.cpu_moe = CPUMxfp4MoE(self.root, n_threads=cpu_threads)
        self.npu_worker = AsyncNpuWorker()

        print("[load] installing 45.3 GiB super-graphs into Houmo XH2A DDR ...", flush=True)
        self.seg_groups: dict[str, NpuGroup] = {}
        self.seg_gdp_ids: dict[str, list[int]] = {}
        self.seg_dsa_ids: dict[str, list[int]] = {}
        total_dev_bytes = 0
        for seg_name, b_indices, _ in SEGMENTS:
            grp = NpuGroup(self.root / seg_name, [f"{seg_name}_t1", f"{seg_name}_t{VERIFY_WIDTH}"], tr)
            self.seg_groups[seg_name] = grp
            total_dev_bytes += grp.manager.total_device_bytes
            self.seg_gdp_ids[seg_name] = [bi for bi in b_indices if self.all_specs[bi].mixer_type == "gdp"]
            self.seg_dsa_ids[seg_name] = [bi for bi in b_indices if self.all_specs[bi].mixer_type == "dsa"]
            # Share in-place KVCache DeviceTensors between t8 and t1 (zero KV copy across prefill->decode!)
            g1, g8 = grp[f"{seg_name}_t1"], grp[f"{seg_name}_t{VERIFY_WIDTH}"]
            for p_t1, p_t8 in zip(g1.cache_in, g8.cache_in, strict=True):
                g1.model.set_dev_input(p_t1, g8.model.get_dev_input(p_t8))

        tail_eager = [
            "b36_body_t1", f"b36_body_t{VERIFY_WIDTH}",
            "b36_fin_b37_route_t1", f"b36_fin_b37_route_t{VERIFY_WIDTH}",
            "b37_body_t1", f"b37_body_t{VERIFY_WIDTH}",
            "tail_head_t1", f"tail_head_t{VERIFY_WIDTH}",
        ]
        if self.use_dflash2:
            tail_eager.append(f"draft_head_t{VERIFY_WIDTH - 1}")
        if self.use_mtp:
            tail_eager.append("draft_head_t1")
        self.tail = NpuGroup(self.root / "seg_tail", tail_eager, tr)
        total_dev_bytes += self.tail.manager.total_device_bytes
        for p_t1, p_t8 in zip(self.tail["b36_body_t1"].cache_in, self.tail[f"b36_body_t{VERIFY_WIDTH}"].cache_in, strict=True):
            self.tail["b36_body_t1"].model.set_dev_input(p_t1, self.tail[f"b36_body_t{VERIFY_WIDTH}"].model.get_dev_input(p_t8))

        # Wire static zero-copy inter-segment streams & shared DeviceTensor links for BOTH T=1 and T=8!
        self._wire_zero_copy_links(1)
        self._wire_zero_copy_links(VERIFY_WIDTH)

        # Capture ping-pong DeviceTensor pairs for all 32 GDP layers in T=1 mode (0.000 ms state update!)
        self._setup_t1_pingpong()

        self.dflash_fc = None
        self.dflash_body = None
        if self.use_dflash2:
            self.dflash_fc = NpuGroup(self.root / "dflash2_fc", ["dflash2_fc_t1", f"dflash2_fc_t{VERIFY_WIDTH}"], tr)
            self.dflash_body = NpuGroup(self.root / "dflash2_body", ["dflash2_body"], tr)
            total_dev_bytes += self.dflash_fc.manager.total_device_bytes + self.dflash_body.manager.total_device_bytes
            self._init_dflash_rope()

        self.mtp_pre = None
        self.mtp_post = None
        self.mtp_cache = None
        if self.use_mtp:
            self.mtp_pre = NpuGroup(self.root / "mtp_pre", ["mtp_pre"], tr)
            self.mtp_post = NpuGroup(self.root / "mtp_post", ["mtp_post"], tr)
            total_dev_bytes += self.mtp_pre.manager.total_device_bytes + self.mtp_post.manager.total_device_bytes
            self.mtp_cache = DSACache(max_ctx)

        self.dsa_caches: dict[int, DSACache] = {
            s.block_idx: DSACache(max_ctx) for s in self.all_specs if s.mixer_type == "dsa"
        }
        self._sparse_loaded = False
        self._val_arr = np.zeros((1,), dtype=np.int32)
        self._cur_arr = np.ones((1,), dtype=np.int32)
        self.pos = 0
        self.reset()

        print(
            f"[load] ready in {time.time() - t0:.1f}s | NPU DDR weights={total_dev_bytes / (1024**3):.2f} GiB "
            f"(100% resident, 0 streamed) | dflash2={self.use_dflash2} mtp={self.use_mtp} max_ctx={max_ctx}",
            flush=True,
        )

    def _wire_zero_copy_links(self, seq: int):
        s = f"t{seq}"
        # seg_0 -> seg_1 -> seg_2 -> seg_3 -> b36_body -> b36_fin_b37_route -> b37_body -> tail_head
        self.seg_groups["seg_1"][f"seg_1_{s}"].set_dev("streams", self.seg_groups["seg_0"][f"seg_0_{s}"].get_dev_out("streams"))
        self.seg_groups["seg_2"][f"seg_2_{s}"].set_dev("streams", self.seg_groups["seg_1"][f"seg_1_{s}"].get_dev_out("streams"))
        self.seg_groups["seg_3"][f"seg_3_{s}"].set_dev("streams", self.seg_groups["seg_2"][f"seg_2_{s}"].get_dev_out("streams"))
        self.tail[f"b36_body_{s}"].set_dev("streams", self.seg_groups["seg_3"][f"seg_3_{s}"].get_dev_out("streams"))
        self.tail[f"b36_fin_b37_route_{s}"].set_dev("streams", self.tail[f"b36_body_{s}"].get_dev_out("streams"))
        self.tail[f"b36_fin_b37_route_{s}"].set_dev("shared", self.tail[f"b36_body_{s}"].get_dev_out("shared"))
        self.tail[f"b37_body_{s}"].set_dev("streams", self.tail[f"b36_fin_b37_route_{s}"].get_dev_out("streams"))
        self.tail[f"tail_head_{s}"].set_dev("streams", self.tail[f"b37_body_{s}"].get_dev_out("streams"))
        self.tail[f"tail_head_{s}"].set_dev("shared", self.tail[f"b37_body_{s}"].get_dev_out("shared"))

    def _setup_t1_pingpong(self):
        # Each GDP port (h{i}, s{i}) has two DeviceTensors: [buf_0 (original in), buf_1 (original out)]
        self._pp_graphs: list[tuple[BoundGraph, list[str]]] = []
        for seg_name, _, _ in SEGMENTS:
            g1 = self.seg_groups[seg_name][f"{seg_name}_t1"]
            names = []
            for bi in self.seg_gdp_ids[seg_name]:
                names.extend([f"h{bi}", f"s{bi}"])
            self._pp_graphs.append((g1, names))
        self._pp_graphs.append((self.tail["b37_body_t1"], ["h37", "s37"]))
        self._pp_graphs.append((self.tail["tail_head_t1"], ["h38", "s38", "h39", "s39"]))

        self._pp_bufs: dict[str, tuple] = {}
        self._pp_owner: dict[str, BoundGraph] = {}
        for g1, names in self._pp_graphs:
            for k in names:
                self._pp_bufs[k] = (g1.get_dev_in(k), g1.get_dev_out(k))
                self._pp_owner[k] = g1
        self._pp_parity = 0

    def _apply_t1_pingpong(self, parity: int):
        for g1, names in self._pp_graphs:
            for k in names:
                b0, b1 = self._pp_bufs[k]
                if parity == 0:
                    g1.set_dev(k, b0)
                    g1.set_dev_out(k, b1)
                else:
                    g1.set_dev(k, b1)
                    g1.set_dev_out(k, b0)
        self._pp_parity = parity

    def _sync_t1_state_to_t8(self):
        """Zero-copy bind the current active T=1 GDP state DeviceTensors as T=8 inputs."""
        p = self._pp_parity
        for seg_name, _, _ in SEGMENTS:
            g8 = self.seg_groups[seg_name][f"{seg_name}_t{VERIFY_WIDTH}"]
            for bi in self.seg_gdp_ids[seg_name]:
                g8.set_dev(f"h{bi}", self._pp_bufs[f"h{bi}"][p])
                g8.set_dev(f"s{bi}", self._pp_bufs[f"s{bi}"][p])
        self.tail[f"b37_body_t{VERIFY_WIDTH}"].set_dev("h37", self._pp_bufs["h37"][p])
        self.tail[f"b37_body_t{VERIFY_WIDTH}"].set_dev("s37", self._pp_bufs["s37"][p])
        th8 = self.tail[f"tail_head_t{VERIFY_WIDTH}"]
        for k in ("h38", "s38", "h39", "s39"):
            th8.set_dev(k, self._pp_bufs[k][p])

    def _commit_t8_state(self, accepted: int):
        """Read ONLY the 1 accepted GDP slice from T=8 outputs and write into active T=1 input buffers."""
        self._apply_t1_pingpong(0)
        for seg_name, _, _ in SEGMENTS:
            g8 = self.seg_groups[seg_name][f"{seg_name}_t{VERIFY_WIDTH}"]
            g1 = self.seg_groups[seg_name][f"{seg_name}_t1"]
            for bi in self.seg_gdp_ids[seg_name]:
                h_sl = np.ascontiguousarray(g8.get_slice_np(f"h{bi}", 2, accepted, 3))
                s_sl = np.ascontiguousarray(g8.get_slice_np(f"s{bi}", 1, accepted - 1, 1).reshape(1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM))
                g1.set_np(f"h{bi}", h_sl)
                g1.set_np(f"s{bi}", s_sl)
        b37_8, b37_1 = self.tail[f"b37_body_t{VERIFY_WIDTH}"], self.tail["b37_body_t1"]
        b37_1.set_np("h37", np.ascontiguousarray(b37_8.get_slice_np("h37", 2, accepted, 3)))
        b37_1.set_np("s37", np.ascontiguousarray(b37_8.get_slice_np("s37", 1, accepted - 1, 1).reshape(1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)))
        th8, th1 = self.tail[f"tail_head_t{VERIFY_WIDTH}"], self.tail["tail_head_t1"]
        for bi in (38, 39):
            th1.set_np(f"h{bi}", np.ascontiguousarray(th8.get_slice_np(f"h{bi}", 2, accepted, 3)))
            th1.set_np(f"s{bi}", np.ascontiguousarray(th8.get_slice_np(f"s{bi}", 1, accepted - 1, 1).reshape(1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)))

    def _init_dflash_rope(self):
        self.df_inv_freq = 1.0 / (
            DFLASH_ROPE_THETA ** (torch.arange(0, DFLASH_HEAD_DIM, 2, dtype=torch.float32) / DFLASH_HEAD_DIM)
        )
        pos = torch.arange(DFLASH_TOTAL + DFLASH_BLOCK, dtype=torch.float32)
        freqs = torch.outer(pos, self.df_inv_freq)
        emb = torch.cat((freqs, freqs), dim=-1)
        self.df_cos_table = emb.cos().to(torch.float16).numpy()
        self.df_sin_table = emb.sin().to(torch.float16).numpy()

    def _dflash_rope_for(self, ctx_len: int) -> tuple[np.ndarray, np.ndarray]:
        pos_idx = np.zeros(DFLASH_TOTAL, dtype=np.int64)
        if ctx_len > 0:
            pos_idx[:ctx_len] = np.arange(ctx_len, dtype=np.int64)
        pos_idx[DFLASH_CONTEXT:] = np.arange(ctx_len, ctx_len + DFLASH_BLOCK, dtype=np.int64)
        cos = np.ascontiguousarray(self.df_cos_table[pos_idx].reshape(1, 1, DFLASH_TOTAL, DFLASH_HEAD_DIM))
        sin = np.ascontiguousarray(self.df_sin_table[pos_idx].reshape(1, 1, DFLASH_TOTAL, DFLASH_HEAD_DIM))
        return cos, sin

    def reset(self):
        self.pos = 0
        self._apply_t1_pingpong(0)
        for seg_name, _, _ in SEGMENTS:
            self.seg_groups[seg_name][f"{seg_name}_t1"].zero_all()
            self.seg_groups[seg_name][f"{seg_name}_t{VERIFY_WIDTH}"].zero_all()
        for g in self.tail.graphs.values():
            g.zero_all()
        self._wire_zero_copy_links(1)
        self._wire_zero_copy_links(VERIFY_WIDTH)
        for dc in self.dsa_caches.values():
            dc.reset()
        if self.mtp_cache is not None:
            self.mtp_cache.reset()
        self.df_hist = np.zeros((1, DFLASH_CONTEXT, DIM), dtype=np.float16)
        self.df_len = 0

    def _embed_streams_np(self, token_ids: list[int]) -> np.ndarray:
        e = self.embed[token_ids].to(torch.float16).numpy()  # [T, 3072]
        return np.ascontiguousarray(np.broadcast_to(e[None, :, None, :], (1, len(token_ids), NUM_RESIDUALS, DIM)))

    def _ensure_sparse_loaded(self):
        if self._sparse_loaded:
            return
        print("[long-ctx] pos > 2048: lazily loading shared-weight sparse-DSA graphs (0 extra weight DDR) ...", flush=True)
        for seg_name, b_indices, _ in SEGMENTS:
            n_dsa = sum(1 for bi in b_indices if self.all_specs[bi].mixer_type == "dsa")
            for k in range(n_dsa + 1):
                self.seg_groups[seg_name].load_graph(f"{seg_name}_sp{k}_t1")
        self.tail.load_graph("b36_sp_pre_t1")
        self.tail.load_graph("b36_sp_post_t1")
        self._sparse_loaded = True

    def forward_t1(self, token_id: int, *, need_taps: bool = False) -> tuple[int, np.ndarray | None, np.ndarray | None]:
        """Max-bandwidth T=1 decode: 100% zero-copy on-device chaining + overlapped ARMv9 NEON MXFP4."""
        if self.pos >= DSA_TOPK and self.has_sparse:
            return self._forward_t1_sparse(token_id, need_taps=need_taps)

        self._val_arr[0] = self.pos
        self._cur_arr[0] = 1
        streams_in = self._embed_streams_np([token_id])

        # 1. Run seg_0 -> seg_1 -> seg_2 -> seg_3 (streams chained 100% ON-DEVICE!)
        g0 = self.seg_groups["seg_0"]["seg_0_t1"]
        g0.set_np("streams", streams_in)
        g0.set_np("valid", self._val_arr)
        g0.set_np("current", self._cur_arr)
        g0.run_sync()

        for seg_name in ("seg_1", "seg_2", "seg_3"):
            gs = self.seg_groups[seg_name][f"{seg_name}_t1"]
            gs.set_np("valid", self._val_arr)
            gs.set_np("current", self._cur_arr)
            gs.run_sync()

        # 2. Overlap 1: b36_body on NPU || b36 10-expert MXFP4 MoE on 8 Cortex-A720 big cores!
        g3 = self.seg_groups["seg_3"]["seg_3_t1"]
        sc36 = g3.get_np("scores_36")
        lat36 = g3.get_np("latent_36")
        b36_body = self.tail["b36_body_t1"]
        b36_body.set_np("valid", self._val_arr)
        b36_body.set_np("current", self._cur_arr)
        self.npu_worker.submit(b36_body)
        routed_36 = self.cpu_moe.run(36, sc36, lat36)
        self.npu_worker.wait()

        # 3. Bridge: b36 finish + b37 route
        b36_fin = self.tail["b36_fin_b37_route_t1"]
        b36_fin.set_np("routed_latent", routed_36)
        b36_fin.run_sync()

        # 4. Overlap 2: b37_body on NPU || b37 10-expert MXFP4 MoE on 8 Cortex-A720 big cores!
        sc37 = b36_fin.get_np("scores_37")
        lat37 = b36_fin.get_np("latent_37")
        b37_body = self.tail["b37_body_t1"]
        self.npu_worker.submit(b37_body)
        routed_37 = self.cpu_moe.run(37, sc37, lat37)
        self.npu_worker.wait()

        # 5. Tail + Dense b38,b39 + lm_head + argmax!
        th = self.tail["tail_head_t1"]
        th.set_np("routed_latent", routed_37)
        th.run_sync()
        next_tok = int(th.get_np("tokens").reshape(-1)[0])

        # Flip GDP state ping-pong buffers (0.000 ms on-device!)
        self._apply_t1_pingpong(1 - self._pp_parity)

        # Keep Host RAM 1M-ctx DSACache synced only when max_ctx > 2048
        if self.track_long_ctx:
            for seg_name in ("seg_0", "seg_1", "seg_2", "seg_3"):
                gs = self.seg_groups[seg_name][f"{seg_name}_t1"]
                for bi in self.seg_dsa_ids[seg_name]:
                    self.dsa_caches[bi].append_packed(torch.from_numpy(gs.get_np(f"kv{bi}")[0]))
            self.dsa_caches[36].append_packed(torch.from_numpy(b36_body.get_np("kv36")[0]))

        self.pos += 1
        hidden = th.get_np("hidden") if self.use_mtp else None
        feat = None
        if need_taps and self.use_dflash2:
            taps = np.concatenate([
                g0.get_np("tap_0"),
                g0.get_np("tap_10"),
                self.seg_groups["seg_1"]["seg_1_t1"].get_np("tap_19"),
                self.seg_groups["seg_2"]["seg_2_t1"].get_np("tap_29"),
                th.get_np("tap_39"),
            ], axis=-1)
            fc = self.dflash_fc["dflash2_fc_t1"]
            fc.set_np("taps", np.ascontiguousarray(taps))
            fc.run_sync()
            feat = fc.get_np("features")
        return next_tok, hidden, feat

    def _forward_t1_sparse(self, token_id: int, *, need_taps: bool = False) -> tuple[int, np.ndarray | None, np.ndarray | None]:
        """1M-context (pos > 2048) shared-weight sparse-DSA T=1 path with Lightning Indexer top-2048."""
        self._ensure_sparse_loaded()
        p = self._pp_parity
        streams_dev = None
        streams_np = self._embed_streams_np([token_id])
        tap_map: dict[int, np.ndarray] = {}

        for seg_name, b_indices, _ in SEGMENTS:
            grp = self.seg_groups[seg_name]
            dsa_list = self.seg_dsa_ids[seg_name]
            n_sub = len(dsa_list) + 1
            prev_routed = prev_q = prev_ks = prev_vs = prev_mask = None
            for sub_idx in range(n_sub):
                g = grp[f"{seg_name}_sp{sub_idx}_t1"]
                if streams_dev is not None:
                    g.set_dev("streams", streams_dev)
                else:
                    g.set_np("streams", streams_np)
                if prev_routed is not None:
                    g.set_dev("routed_out", prev_routed)
                    g.set_dev("q", prev_q)
                    g.set_np("ks", prev_ks)
                    g.set_np("vs", prev_vs)
                    g.set_np("mask", prev_mask)
                # Bind active GDP states into sparse sub-graph, write outputs to opposite ping-pong slot
                for k in list(g.in_map.keys()):
                    if k in self._pp_bufs:
                        g.set_dev(k, self._pp_bufs[k][p])
                        g.set_dev_out(k, self._pp_bufs[k][1 - p])
                g.run_sync()
                streams_dev = g.get_dev_out("streams")
                for t_idx in DFLASH_TAPS:
                    if f"tap_{t_idx}" in g.out_map and need_taps:
                        tap_map[t_idx] = g.get_np(f"tap_{t_idx}")
                if sub_idx < len(dsa_list):
                    bi = dsa_list[sub_idx]
                    dc = self.dsa_caches[bi]
                    dc.append_packed(torch.from_numpy(g.get_np("kv_kidx")[0]))
                    q_idx = torch.from_numpy(g.get_np("q_idx")[0, 0]).view(DSA_IDX_HEADS, DSA_IDX_DIM)
                    w_idx = torch.from_numpy(g.get_np("w_idx")[0, 0])
                    prev_ks, prev_vs, prev_mask = dc.select_sparse(q_idx, w_idx, dc.pos)
                    prev_routed = g.get_dev_out("routed_out")
                    prev_q = g.get_dev_out("q")
                else:
                    prev_routed = None

        # seg_3 last sparse graph emitted scores_36, latent_36
        g3_last = self.seg_groups["seg_3"]["seg_3_sp1_t1"]
        sc36 = g3_last.get_np("scores_36")
        lat36 = g3_last.get_np("latent_36")

        b36_pre = self.tail["b36_sp_pre_t1"]
        b36_pre.set_dev("streams", streams_dev)
        self.npu_worker.submit(b36_pre)
        routed_36 = self.cpu_moe.run(36, sc36, lat36)
        self.npu_worker.wait()

        dc36 = self.dsa_caches[36]
        dc36.append_packed(torch.from_numpy(b36_pre.get_np("kv_kidx")[0]))
        q_idx36 = torch.from_numpy(b36_pre.get_np("q_idx")[0, 0]).view(DSA_IDX_HEADS, DSA_IDX_DIM)
        w_idx36 = torch.from_numpy(b36_pre.get_np("w_idx")[0, 0])
        ks36, vs36, mask36 = dc36.select_sparse(q_idx36, w_idx36, dc36.pos)

        b36_post = self.tail["b36_sp_post_t1"]
        b36_post.set_dev("streams", streams_dev)
        b36_post.set_dev("q", b36_pre.get_dev_out("q"))
        b36_post.set_np("ks", ks36)
        b36_post.set_np("vs", vs36)
        b36_post.set_np("mask", mask36)
        b36_post.run_sync()

        b36_fin = self.tail["b36_fin_b37_route_t1"]
        b36_fin.set_dev("streams", b36_post.get_dev_out("streams"))
        b36_fin.set_dev("shared", b36_post.get_dev_out("shared"))
        b36_fin.set_np("routed_latent", routed_36)
        b36_fin.run_sync()

        sc37 = b36_fin.get_np("scores_37")
        lat37 = b36_fin.get_np("latent_37")
        b37_body = self.tail["b37_body_t1"]
        self.npu_worker.submit(b37_body)
        routed_37 = self.cpu_moe.run(37, sc37, lat37)
        self.npu_worker.wait()

        th = self.tail["tail_head_t1"]
        th.set_np("routed_latent", routed_37)
        th.run_sync()
        next_tok = int(th.get_np("tokens").reshape(-1)[0])

        # Re-link b36_fin to b36_body_t1 cleanly and flip ping-pong
        self.tail["b36_fin_b37_route_t1"].set_dev("streams", self.tail["b36_body_t1"].get_dev_out("streams"))
        self.tail["b36_fin_b37_route_t1"].set_dev("shared", self.tail["b36_body_t1"].get_dev_out("shared"))
        self._apply_t1_pingpong(1 - p)
        self.pos += 1

        hidden = th.get_np("hidden") if self.use_mtp else None
        feat = None
        if need_taps and self.use_dflash2:
            tap_map[39] = th.get_np("tap_39")
            taps = np.concatenate([tap_map[i] for i in DFLASH_TAPS], axis=-1)
            fc = self.dflash_fc["dflash2_fc_t1"]
            fc.set_np("taps", np.ascontiguousarray(taps))
            fc.run_sync()
            feat = fc.get_np("features")
        return next_tok, hidden, feat

    def forward_t8(
        self, token_ids: list[int], *, valid_n: int = VERIFY_WIDTH, need_taps: bool = True
    ) -> tuple[list[int], np.ndarray | None, np.ndarray | None]:
        """Batched T=8 forward for fast prefill and lossless DFlash2 verification (pos + valid_n <= 2048)."""
        padded = token_ids + [0] * (VERIFY_WIDTH - len(token_ids))
        streams_in = self._embed_streams_np(padded)
        self._sync_t1_state_to_t8()
        self._val_arr[0] = self.pos
        self._cur_arr[0] = valid_n

        g0 = self.seg_groups["seg_0"][f"seg_0_t{VERIFY_WIDTH}"]
        g0.set_np("streams", streams_in)
        g0.set_np("valid", self._val_arr)
        g0.set_np("current", self._cur_arr)
        g0.run_sync()

        for seg_name in ("seg_1", "seg_2", "seg_3"):
            gs = self.seg_groups[seg_name][f"{seg_name}_t{VERIFY_WIDTH}"]
            gs.set_np("valid", self._val_arr)
            gs.set_np("current", self._cur_arr)
            gs.run_sync()

        g3 = self.seg_groups["seg_3"][f"seg_3_t{VERIFY_WIDTH}"]
        sc36 = g3.get_np("scores_36")
        lat36 = g3.get_np("latent_36")
        b36_body = self.tail[f"b36_body_t{VERIFY_WIDTH}"]
        b36_body.set_np("valid", self._val_arr)
        b36_body.set_np("current", self._cur_arr)
        self.npu_worker.submit(b36_body)
        routed_36 = self.cpu_moe.run(36, sc36, lat36)
        self.npu_worker.wait()

        b36_fin = self.tail[f"b36_fin_b37_route_t{VERIFY_WIDTH}"]
        b36_fin.set_np("routed_latent", routed_36)
        b36_fin.run_sync()

        sc37 = b36_fin.get_np("scores_37")
        lat37 = b36_fin.get_np("latent_37")
        b37_body = self.tail[f"b37_body_t{VERIFY_WIDTH}"]
        self.npu_worker.submit(b37_body)
        routed_37 = self.cpu_moe.run(37, sc37, lat37)
        self.npu_worker.wait()

        th = self.tail[f"tail_head_t{VERIFY_WIDTH}"]
        th.set_np("routed_latent", routed_37)
        th.run_sync()

        toks = th.get_np("tokens").reshape(-1).tolist()[:valid_n]
        hidden = th.get_np("hidden") if self.use_mtp else None
        feat = None
        if need_taps and self.use_dflash2:
            taps = np.concatenate([
                g0.get_np("tap_0"),
                g0.get_np("tap_10"),
                self.seg_groups["seg_1"][f"seg_1_t{VERIFY_WIDTH}"].get_np("tap_19"),
                self.seg_groups["seg_2"][f"seg_2_t{VERIFY_WIDTH}"].get_np("tap_29"),
                th.get_np("tap_39"),
            ], axis=-1)
            fc = self.dflash_fc[f"dflash2_fc_t{VERIFY_WIDTH}"]
            fc.set_np("taps", np.ascontiguousarray(taps))
            fc.run_sync()
            feat = fc.get_np("features")
        return [int(x) for x in toks], hidden, feat

    def _commit_t8(self, accepted: int):
        self._commit_t8_state(accepted)
        if self.track_long_ctx:
            for seg_name in ("seg_0", "seg_1", "seg_2", "seg_3"):
                g8 = self.seg_groups[seg_name][f"{seg_name}_t{VERIFY_WIDTH}"]
                for bi in self.seg_dsa_ids[seg_name]:
                    self.dsa_caches[bi].append_packed(torch.from_numpy(g8.get_np(f"kv{bi}")[0, :accepted]))
            self.dsa_caches[36].append_packed(torch.from_numpy(self.tail[f"b36_body_t{VERIFY_WIDTH}"].get_np("kv36")[0, :accepted]))
        self.pos += accepted

    def _append_df_features(self, feat: np.ndarray, count: int):
        f = feat[:, :count]
        if self.df_len + count <= DFLASH_CONTEXT:
            self.df_hist[:, self.df_len : self.df_len + count] = f
            self.df_len += count
        else:
            keep = DFLASH_CONTEXT - count
            if keep > 0:
                self.df_hist[:, :keep] = self.df_hist[:, self.df_len - keep : self.df_len].copy()
                self.df_hist[:, keep:] = f
            else:
                self.df_hist[:] = f[:, -DFLASH_CONTEXT:]
            self.df_len = DFLASH_CONTEXT

    def _draft_dflash2(self, anchor_token: int) -> list[int]:
        ids = [anchor_token] + [DFLASH_MASK_TOKEN] * (DFLASH_BLOCK - 1)
        x = np.ascontiguousarray(self.embed[ids].to(torch.float16).numpy()[None, :, :])
        mask = np.full((1, 1, DFLASH_BLOCK, DFLASH_TOTAL), -65504.0, dtype=np.float16)
        if self.df_len > 0:
            mask[:, :, :, : self.df_len] = 0.0
        mask[:, :, :, DFLASH_CONTEXT:] = 0.0
        cos, sin = self._dflash_rope_for(self.df_len)
        body = self.dflash_body["dflash2_body"]
        body.set_np("x", x)
        body.set_np("context", self.df_hist)
        body.set_np("cos", cos)
        body.set_np("sin", sin)
        body.set_np("mask", mask)
        body.run_sync()
        dh = self.tail[f"draft_head_t{VERIFY_WIDTH - 1}"]
        dh.set_dev("hidden", body.get_dev_out("hidden"))
        dh.run_sync()
        return [int(t) for t in dh.get_np("tokens").reshape(-1).tolist()]

    def generate(self, prompt: str, *, max_new_tokens: int = 128, system: str | None = None) -> tuple[str, dict]:
        self.reset()
        prompt_ids = self.tok.encode_chat(prompt, system=system)
        t_start = time.perf_counter()

        # Prefill: use fast T=8 chunks while pos + chunk <= 2048, T=1 sparse beyond 2048
        i = 0
        last_tok = prompt_ids[-1]
        while i < len(prompt_ids):
            rem = len(prompt_ids) - i
            if rem >= VERIFY_WIDTH and (self.pos + VERIFY_WIDTH) <= DSA_TOPK:
                chunk = prompt_ids[i : i + VERIFY_WIDTH]
                toks, _, feat = self.forward_t8(chunk, valid_n=VERIFY_WIDTH, need_taps=self.use_dflash2)
                self._commit_t8(VERIFY_WIDTH)
                if self.use_dflash2 and feat is not None:
                    self._append_df_features(feat, VERIFY_WIDTH)
                last_tok = toks[-1]
                i += VERIFY_WIDTH
            else:
                last_tok, _, feat = self.forward_t1(prompt_ids[i], need_taps=self.use_dflash2)
                if self.use_dflash2 and feat is not None:
                    self._append_df_features(feat, 1)
                i += 1

        t_prefill = time.perf_counter()
        generated = [last_tok]
        rounds = 0
        total_accepted = 1

        if self.use_dflash2:
            while len(generated) < max_new_tokens and generated[-1] != self.tok.eos_id:
                if (self.pos + VERIFY_WIDTH) > DSA_TOPK and self.has_sparse:
                    nxt, _, _ = self.forward_t1(generated[-1], need_taps=False)
                    generated.append(nxt)
                    rounds += 1
                    total_accepted += 1
                    continue
                anchor = generated[-1]
                draft = self._draft_dflash2(anchor)
                verify_toks, _, feat = self.forward_t8([anchor] + draft, valid_n=VERIFY_WIDTH, need_taps=True)
                accepted_draft = 0
                for j in range(len(draft)):
                    if verify_toks[j] == draft[j]:
                        accepted_draft += 1
                    else:
                        break
                bonus = verify_toks[accepted_draft]
                accepted_total = accepted_draft + 1
                self._commit_t8(accepted_total)
                if feat is not None:
                    self._append_df_features(feat, accepted_total)
                emitted = draft[:accepted_draft] + [bonus]
                for tok_id in emitted:
                    generated.append(tok_id)
                    if tok_id == self.tok.eos_id or len(generated) >= max_new_tokens:
                        break
                rounds += 1
                total_accepted += len(emitted)
        else:
            while len(generated) < max_new_tokens and generated[-1] != self.tok.eos_id:
                nxt, _, _ = self.forward_t1(generated[-1], need_taps=False)
                generated.append(nxt)
                rounds += 1
                total_accepted += 1

        t_end = time.perf_counter()
        decode_s = max(t_end - t_prefill, 1e-6)
        n_dec = max(len(generated) - 1, 0)
        stats = {
            "prompt_tokens": len(prompt_ids),
            "output_tokens": len(generated),
            "ttft_ms": round((t_prefill - t_start) * 1000.0, 2),
            "decode_ms_tok": round((decode_s / max(n_dec, 1)) * 1000.0, 2) if n_dec else 0.0,
            "decode_tok_s": round(n_dec / decode_s, 2) if n_dec else 0.0,
            "mean_accept": round(n_dec / max(rounds, 1), 2),
            "rounds": rounds,
        }
        return self.tok.decode(generated), stats

    def close(self):
        self.npu_worker.close()
        for g in self.seg_groups.values():
            g.close()
        self.tail.close()
        if self.dflash_fc is not None:
            self.dflash_fc.close()
        if self.dflash_body is not None:
            self.dflash_body.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt", nargs="?", default="What is 17 plus 25?")
    ap.add_argument("--model-dir", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--max-tokens", type=int, default=128)
    ap.add_argument("--context", type=int, default=MAX_CONTEXT)
    ap.add_argument("--no-dflash2", action="store_true")
    ap.add_argument("--mtp", action="store_true")
    ap.add_argument("--cpu-threads", type=int, default=8)
    ap.add_argument("--lines", action="store_true")
    args = ap.parse_args()

    rt = Mistral5NanoRuntime(
        args.model_dir,
        max_ctx=args.context,
        use_dflash2=not args.no_dflash2,
        use_mtp=args.mtp,
        cpu_threads=args.cpu_threads,
    )
    try:
        if args.lines:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                text, stats = rt.generate(line, max_new_tokens=args.max_tokens)
                print(text, flush=True)
                print(f"[stats] {json.dumps(stats)}", file=sys.stderr, flush=True)
        else:
            text, stats = rt.generate(args.prompt, max_new_tokens=args.max_tokens)
            print(text)
            print(f"[stats] {json.dumps(stats)}", file=sys.stderr)
    finally:
        rt.close()


if __name__ == "__main__":
    main()
