"""Roofline v3 runtime for Mistral 5 Nano (NemoChonk-Nano-95B-A7B) on Tiiny Pocket NPU.

- 5 balanced NPU-DDR-resident super-graphs (seg_0..seg_4 + seg_tail, ~45.1 GiB / 47.875 GiB)
- Zero-copy (x0, x1, x2) DeviceTensor chaining, GDP ping-pong, and in-place KVCache(2048) FlashAttention
- Zero-GIL C async pool: main thread on cpu0 drives NPU while 7 Cortex-A720 big cores run overlapped
  MXFP4 Shortcut-MoE (blocks 36 & 37), parallel NEON DSA KV quant, and NEON 128K Viterbi CandidateSelector
- Adaptive DFlash2 speculative decoding (--dflash2): zero-DDR 128K draft head + CandidateSelector Viterbi
  + odd verify widths T=3 & T=7 + per-segment zero-weight on-device GDP commit (~1.8 ms vs 67.6 ms CPU)
- 1M-token (1,048,576) context via lazy shared-weight sparse-DSA graphs + Host INT8 Lightning Indexer
"""

from __future__ import annotations

import argparse
import ctypes
import json
import subprocess
import sys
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
    DFLASH_SELECTOR_RANK,
    DFLASH_SELECTOR_TOPK,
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
    VOCAB_SIZE,
    TekkenTokenizer,
    build_block_specs,
)

DFLASH_CONTEXT = 176
DFLASH_TOTAL = DFLASH_CONTEXT + DFLASH_BLOCK
VERIFY_WIDTHS = (3, 7)
VERIFY_WIDTH = 7
DRAFT_LEN = VERIFY_WIDTH - 1  # 6
HALF_VOCAB = VOCAB_SIZE // 2  # 131072
QKV_WIDTH = 24 * 128 + 24 * 3 * 128 + 24 * 3 * 64  # 16896

SEGMENTS = [
    ("seg_0", list(range(0, 9)), False),
    ("seg_1", list(range(9, 16)), False),
    ("seg_2", list(range(16, 23)), False),
    ("seg_3", list(range(23, 30)), False),
    ("seg_4", list(range(30, 36)), True),
]
SEG_NAMES = [s[0] for s in SEGMENTS]
TAP_OWNER = {0: "seg_0", 10: "seg_1", 19: "seg_2", 29: "seg_3"}
CPU_MOE_BLOCKS = (36, 37)
STREAM_KEYS = ("x0", "x1", "x2")


class BoundGraph:
    """Loaded tiiny_runtime.Model with logical->physical port maps and DeviceTensor helpers."""

    def __init__(self, hmm_path: Path, ports_path: Path, manager, tr, *, dummy_tensors: list[str] | None = None):
        opt = tr.Option(manager)
        if dummy_tensors:
            opt.set_dummy_tensors(dummy_tensors)
        self.model = tr.load(str(hmm_path), option=opt)
        ports = json.loads(ports_path.read_text())
        raw_in: list[str] = ports["inputs"]
        raw_out: list[str] = ports["outputs"]
        g_in = [item[0] for item in ports["graph_inputs"]]
        g_out = list(ports["graph_results"])
        self.in_map: dict[str, str] = dict(zip(g_in, raw_in[: len(g_in)], strict=True))
        self.out_map: dict[str, str] = dict(zip(g_out, raw_out[: len(g_out)], strict=True))
        self.cache_in: list[str] = sorted(
            ports.get("cache_layouts", {}).keys(),
            key=lambda s: int(s[3:]) if s.startswith("arg") and s[3:].isdigit() else 0,
        )
        self.all_inputs: list[str] = list(raw_in)
        dummy_set = set(dummy_tensors or ())
        for p in raw_in:
            if p not in dummy_set:
                self.model.zero_input(p)

    def zero_all(self, *, skip_caches: bool = False):
        skip = set(self.cache_in) if skip_caches else ()
        for p in self.all_inputs:
            if p not in skip:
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

    def run_sync(self):
        self.model.run()
        self.model.sync()

    def close(self):
        self.model.close()


class NpuGroup:
    """One WeightManager owning one weights.bin shared by multiple BoundGraphs."""

    def __init__(self, folder: Path, eager_graphs: list[str], tr):
        self.folder = Path(folder)
        self.tr = tr
        self.manager = tr.WeightManager(0)
        with tr.WeightPackage(str(self.folder / "weights.bin.json")) as pkg:
            pkg.install(self.manager)
        self.graphs: dict[str, BoundGraph] = {}
        for g in eager_graphs:
            self.load_graph(g)

    def load_graph(self, name: str, *, dummy_cache_ports: bool = False) -> BoundGraph:
        if name not in self.graphs:
            ports_path = self.folder / "ports" / f"{name}.json"
            dummy = None
            if dummy_cache_ports:
                ports = json.loads(ports_path.read_text())
                dummy = sorted(
                    ports.get("cache_layouts", {}).keys(),
                    key=lambda s: int(s[3:]) if s.startswith("arg") and s[3:].isdigit() else 0,
                )
            self.graphs[name] = BoundGraph(
                self.folder / f"{name}_graph.strip.hmm",
                ports_path,
                self.manager,
                self.tr,
                dummy_tensors=dummy,
            )
        return self.graphs[name]

    def __getitem__(self, name: str) -> BoundGraph:
        return self.graphs[name]

    def close(self):
        for g in self.graphs.values():
            g.close()
        self.graphs.clear()
        if self.manager is not None and hasattr(self.manager, "close"):
            self.manager.close()
        self.manager = None


class DSACache:
    """1M-context INT8 per-128-block KV cache + INT8 per-row Lightning Indexer K cache in Host RAM."""

    def __init__(self, max_ctx: int):
        self.max_ctx = max_ctx
        self.cap = min(max_ctx, 4096)
        self.pos = 0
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

    def append_packed_np(self, arr_fp16: np.ndarray, quant_fn=None):
        t = arr_fp16.shape[0]
        self._ensure(self.pos + t)
        if quant_fn is not None:
            buf = np.ascontiguousarray(arr_fp16, dtype=np.float16)
            p = self.pos
            quant_fn(
                t, buf.ctypes.data,
                self.k_q[p].data_ptr(), self.k_s[p].data_ptr(),
                self.v_q[p].data_ptr(), self.v_s[p].data_ptr(),
                self.ik_q[p].data_ptr(), self.ik_s[p].data_ptr(),
            )
            self.pos = p + t
        else:
            self.append_packed(torch.from_numpy(arr_fp16))

    def append_packed(self, kv_kidx: torch.Tensor):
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
    """Zero-GIL ARMv9 NEON 7-big-core async pool for MXFP4 MoE, DSA quant, and 128K Viterbi selector."""

    def __init__(self, root: Path, n_threads: int = 7):
        self.n_threads = n_threads
        so_path = self._ensure_so(root)
        self.lib = ctypes.CDLL(str(so_path))
        self.lib.mxfp4_init_async_pool.argtypes = [ctypes.c_int]
        self.lib.mxfp4_prewake.argtypes = [ctypes.c_int, ctypes.c_int]
        self.lib.mxfp4_prewake_delayed.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        self.lib.mxfp4_cooldown.argtypes = []
        self.lib.dsa_quant_packed_fp16.argtypes = [
            ctypes.c_int, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p,
        ]
        self.lib.dsa_quant_batch_submit.argtypes = [
            ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        self.lib.dsa_quant_batch_wait.argtypes = []
        self.lib.mxfp4_moe_submit_fp16.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_float,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int,
        ]
        self.lib.mxfp4_moe_wait_fp16.argtypes = [ctypes.c_void_p]
        self.lib.dflash2_select_viterbi_fp16.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        self.lib.mxfp4_init_async_pool(n_threads)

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
        self._outs = {
            1: np.empty((1, 1, MOE_LATENT), dtype=np.float16),
            3: np.empty((1, 3, MOE_LATENT), dtype=np.float16),
            7: np.empty((1, 7, MOE_LATENT), dtype=np.float16),
        }
        self._pending_out: np.ndarray | None = None
        self._dsa_ptrs = [np.empty(16, dtype=np.uint64) for _ in range(7)]
        self._dsa_keep: list[np.ndarray] = []
        self._sel_toks = np.empty(DRAFT_LEN, dtype=np.int32)
        self._sel_probs = np.empty(DRAFT_LEN, dtype=np.float32)
        self._sel_exp = np.empty(1, dtype=np.float32)

    @staticmethod
    def _ensure_so(root: Path) -> Path:
        c_src = root / "mxfp4_moe.c"
        if not c_src.is_file():
            c_src = Path(__file__).resolve().parent / "mxfp4_moe.c"
        so_out = root / "libmxfp4_moe.so"
        if so_out.is_file() and (not c_src.is_file() or so_out.stat().st_mtime >= c_src.stat().st_mtime):
            return so_out
        if not c_src.is_file():
            fallback = root.parent / "libmxfp4_moe.so"
            if fallback.is_file():
                return fallback
        subprocess.run(
            ["gcc", "-O3", "-march=armv9-a+fp16+dotprod+i8mm", "-mtune=cortex-a710", "-shared", "-fPIC", "-pthread", str(c_src), "-lm", "-o", str(so_out)],
            check=True,
        )
        return so_out

    def prewake(self, warmup_us: int = 200, hot_us: int = 0):
        self.lib.mxfp4_prewake(warmup_us, hot_us)

    def prewake_delayed(self, delay_us: int, warmup_us: int = 400, hot_us: int = 4000):
        self.lib.mxfp4_prewake_delayed(delay_us, warmup_us, hot_us)

    def cooldown(self):
        self.lib.mxfp4_cooldown()

    def submit_async(self, bidx: int, scores_fp16: np.ndarray, latent_fp16: np.ndarray, *, stay_hot_us: int = 0) -> None:
        layer = self.layers[bidx]
        t = scores_fp16.shape[1]
        self._sc_keep = np.ascontiguousarray(scores_fp16, dtype=np.float16)
        self._lat_keep = np.ascontiguousarray(latent_fp16, dtype=np.float16)
        self._pending_out = self._outs[t]
        self.lib.mxfp4_moe_submit_fp16(
            t, MOE_EXPERTS, MOE_TOPK, MOE_LATENT, MOE_HIDDEN, MOE_ROUTED_SCALE,
            self._sc_keep.ctypes.data, layer["router_biases"].ctypes.data, self._lat_keep.ctypes.data,
            layer["w1_q"].ctypes.data, layer["w1_s"].ctypes.data,
            layer["w2_q"].ctypes.data, layer["w2_s"].ctypes.data,
            stay_hot_us,
        )

    def wait_async(self) -> np.ndarray:
        out = self._pending_out
        assert out is not None
        self.lib.mxfp4_moe_wait_fp16(out.ctypes.data)
        self._pending_out = None
        return out

    def submit_dsa_quant(self, items: list[tuple[DSACache, np.ndarray]]) -> None:
        n = len(items)
        if n == 0:
            return
        t = items[0][1].shape[0]
        p_pack, p_kq, p_ks, p_vq, p_vs, p_ikq, p_iks = self._dsa_ptrs
        self._dsa_keep = []
        for i, (dc, arr) in enumerate(items):
            dc._ensure(dc.pos + t)
            buf = np.ascontiguousarray(arr, dtype=np.float16)
            self._dsa_keep.append(buf)
            p = dc.pos
            p_pack[i] = buf.ctypes.data
            p_kq[i] = dc.k_q[p].data_ptr()
            p_ks[i] = dc.k_s[p].data_ptr()
            p_vq[i] = dc.v_q[p].data_ptr()
            p_vs[i] = dc.v_s[p].data_ptr()
            p_ikq[i] = dc.ik_q[p].data_ptr()
            p_iks[i] = dc.ik_s[p].data_ptr()
            dc.pos = p + t
        self.lib.dsa_quant_batch_submit(
            n, t,
            p_pack.ctypes.data, p_kq.ctypes.data, p_ks.ctypes.data,
            p_vq.ctypes.data, p_vs.ctypes.data, p_ikq.ctypes.data, p_iks.ctypes.data,
        )

    def wait_dsa_quant(self) -> None:
        self.lib.dsa_quant_batch_wait()
        self._dsa_keep = []

    def select_dflash2_viterbi(
        self,
        anchor_tok: int,
        logits_fp16: np.ndarray,
        gates_fp16: np.ndarray | None,
        pred_fp16: np.ndarray | None,
        succ_fp16: np.ndarray | None,
    ) -> tuple[list[int], np.ndarray, float]:
        lg = np.ascontiguousarray(logits_fp16, dtype=np.float16)
        k = lg.shape[0]
        v = lg.shape[1]
        gt_ptr = 0
        pr_ptr = 0
        su_ptr = 0
        if gates_fp16 is not None and pred_fp16 is not None and succ_fp16 is not None:
            gt = np.ascontiguousarray(gates_fp16, dtype=np.float16)
            gt_ptr = gt.ctypes.data
            pr_ptr = pred_fp16.ctypes.data
            su_ptr = succ_fp16.ctypes.data
        self.lib.dflash2_select_viterbi_fp16(
            k, v, DFLASH_SELECTOR_RANK, DFLASH_SELECTOR_TOPK, anchor_tok,
            lg.ctypes.data, gt_ptr, pr_ptr, su_ptr,
            self._sel_toks.ctypes.data, self._sel_probs.ctypes.data, self._sel_exp.ctypes.data,
        )
        return self._sel_toks[:k].tolist(), self._sel_probs[:k].copy(), float(self._sel_exp[0])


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
        use_dflash2: bool = False,
        use_mtp: bool = False,
        verify_width: str = "auto",
        cpu_threads: int = 7,
    ):
        import tiiny_runtime as tr

        _try_unlock_max_clock()
        torch.set_num_threads(1)
        self.root = Path(root)
        self.max_ctx = max_ctx
        self.all_specs = build_block_specs()
        self.tok = TekkenTokenizer(self.root / "tekken.json")
        self.manifest = json.loads((self.root / "artifacts.json").read_text())
        self.use_dflash2 = use_dflash2 and self.manifest.get("has_dflash2", False)
        self.use_mtp = (not self.use_dflash2) and use_mtp and self.manifest.get("has_mtp", False)
        self.verify_width_mode = verify_width  # "auto" | "3" | "7"
        self.has_sparse = self.manifest.get("has_sparse_long_ctx", False)
        self.track_long_ctx = self.has_sparse and (max_ctx > DSA_TOPK)

        t0 = time.time()
        print("[load] loading FP16 tok_embeddings + ARMv9 NEON MXFP4 CPU experts ...", flush=True)
        with safe_open(self.root / "tok_embeddings.safetensors", framework="pt") as f:
            self.embed_f16 = np.ascontiguousarray(f.get_tensor("tok_embeddings.weight").to(torch.float16).numpy())
        self._x_bufs = {
            seq: np.empty((1, seq, DIM), dtype=np.float16) for seq in (1, *VERIFY_WIDTHS)
        }
        self.cpu_moe = CPUMxfp4MoE(self.root, n_threads=cpu_threads)

        print("[load] installing v3 super-graphs into Houmo XH2A DDR ...", flush=True)
        self._tw_loaded: dict[int, bool] = {w: False for w in VERIFY_WIDTHS}
        self.seg_groups: dict[str, NpuGroup] = {}
        self.seg_gdp_ids: dict[str, list[int]] = {}
        self.seg_dsa_ids: dict[str, list[int]] = {}
        total_dev_bytes = 0
        for seg_name, b_indices, _ in SEGMENTS:
            grp = NpuGroup(self.root / seg_name, [f"{seg_name}_t1"], tr)
            self.seg_groups[seg_name] = grp
            total_dev_bytes += grp.manager.total_device_bytes
            self.seg_gdp_ids[seg_name] = [bi for bi in b_indices if self.all_specs[bi].mixer_type == "gdp"]
            self.seg_dsa_ids[seg_name] = [bi for bi in b_indices if self.all_specs[bi].mixer_type == "dsa"]

        tail_eager = ["b36_body_t1", "b36_fin_b37_route_t1", "b37_body_t1", "tail_head_t1"]
        if self.use_dflash2:
            tail_eager.append(f"draft_head_128k_t{DRAFT_LEN}")
        if self.use_mtp:
            tail_eager.append("draft_head_t1")
        self.tail = NpuGroup(self.root / "seg_tail", tail_eager, tr)
        total_dev_bytes += self.tail.manager.total_device_bytes

        self._wire_zero_copy_links(1)
        self._setup_t1_pingpong()

        self.dflash_fc = None
        self.dflash_body = None
        self.sel_pred: np.ndarray | None = None
        self.sel_succ: np.ndarray | None = None
        if self.use_dflash2:
            fc_graphs = ["dflash2_fc_t1"] + [f"dflash2_fc_t{w}" for w in VERIFY_WIDTHS]
            self.dflash_fc = NpuGroup(self.root / "dflash2_fc", fc_graphs, tr)
            self.dflash_body = NpuGroup(self.root / "dflash2_body", ["dflash2_body"], tr)
            total_dev_bytes += self.dflash_fc.manager.total_device_bytes + self.dflash_body.manager.total_device_bytes
            # Zero-copy chain dflash2_body.hidden -> draft_head_128k_t6.hidden
            self.tail[f"draft_head_128k_t{DRAFT_LEN}"].set_dev("hidden", self.dflash_body["dflash2_body"].get_dev_out("hidden"))
            sel_path = self.root / "dflash2_selector_128k.safetensors"
            if sel_path.is_file():
                with safe_open(sel_path, framework="numpy") as f:
                    self.sel_pred = np.ascontiguousarray(f.get_tensor("predecessor_codebook"))
                    self.sel_succ = np.ascontiguousarray(f.get_tensor("successor_codebook"))
            self._init_dflash_rope()
            for w in VERIFY_WIDTHS:
                if self.verify_width_mode == "auto" or self.verify_width_mode == str(w):
                    self._ensure_tw_loaded(w)
            if not self._tw_loaded[VERIFY_WIDTH]:
                self._ensure_tw_loaded(VERIFY_WIDTH)

        self.mtp_pre = None
        self.mtp_post = None
        self.mtp_cache = None
        if self.use_mtp:
            self.mtp_pre = NpuGroup(self.root / "mtp_pre", ["mtp_pre"], tr)
            self.mtp_post = NpuGroup(self.root / "mtp_post", ["mtp_post"], tr)
            total_dev_bytes += self.mtp_pre.manager.total_device_bytes + self.mtp_post.manager.total_device_bytes
            self.mtp_cache = DSACache(max_ctx)
            self._ensure_tw_loaded(3)

        self.dsa_caches: dict[int, DSACache] = {
            s.block_idx: DSACache(max_ctx) for s in self.all_specs if s.mixer_type == "dsa"
        }
        self._sparse_loaded = False
        self._val_arr = np.zeros((1,), dtype=np.int32)
        self._cur_arr = np.ones((1,), dtype=np.int32)
        self._acc_arr = np.zeros((1,), dtype=np.int32)
        self._hst_arr = np.ones((1,), dtype=np.int32)
        self.pos = 0
        self.reset()

        print(
            f"[load] ready in {time.time() - t0:.1f}s | NPU DDR weights={total_dev_bytes / (1024**3):.2f} GiB "
            f"(100% resident, 0 streamed) | dflash2={self.use_dflash2}({self.verify_width_mode}) mtp={self.use_mtp} max_ctx={max_ctx}",
            flush=True,
        )

    def _ensure_tw_loaded(self, width: int):
        """Lazy-load T=width graphs + zero-weight on-device commit_w{width}, sharing t1 KVCache (0 extra KV DDR)."""
        if self._tw_loaded[width]:
            return
        for seg_name, _, _ in SEGMENTS:
            grp = self.seg_groups[seg_name]
            g1 = grp[f"{seg_name}_t1"]
            gw = grp.load_graph(f"{seg_name}_t{width}", dummy_cache_ports=True)
            for p_t1, p_tw in zip(g1.cache_in, gw.cache_in, strict=True):
                gw.model.set_dev_input(p_tw, g1.model.get_dev_input(p_t1))
            cm = grp.load_graph(f"{seg_name}_commit_w{width}")
            for bi in self.seg_gdp_ids[seg_name]:
                cm.set_dev(f"h{bi}", gw.get_dev_out(f"h{bi}"))
                cm.set_dev(f"s{bi}", gw.get_dev_out(f"s{bi}"))
                cm.set_dev_out(f"h{bi}", self._pp_bufs[f"h{bi}"][0])
                cm.set_dev_out(f"s{bi}", self._pp_bufs[f"s{bi}"][0])

        b36w = self.tail.load_graph(f"b36_body_t{width}", dummy_cache_ports=True)
        for p_t1, p_tw in zip(self.tail["b36_body_t1"].cache_in, b36w.cache_in, strict=True):
            b36w.model.set_dev_input(p_tw, self.tail["b36_body_t1"].model.get_dev_input(p_t1))
        for name in ("b36_fin_b37_route", "b37_body", "tail_head"):
            self.tail.load_graph(f"{name}_t{width}")
        tcm = self.tail.load_graph(f"tail_commit_w{width}")
        tcm.set_dev("h37", self.tail[f"b37_body_t{width}"].get_dev_out("h37"))
        tcm.set_dev("s37", self.tail[f"b37_body_t{width}"].get_dev_out("s37"))
        thw = self.tail[f"tail_head_t{width}"]
        for bi in (38, 39):
            tcm.set_dev(f"h{bi}", thw.get_dev_out(f"h{bi}"))
            tcm.set_dev(f"s{bi}", thw.get_dev_out(f"s{bi}"))
        for bi in (37, 38, 39):
            tcm.set_dev_out(f"h{bi}", self._pp_bufs[f"h{bi}"][0])
            tcm.set_dev_out(f"s{bi}", self._pp_bufs[f"s{bi}"][0])

        # Share scalar accept_idx & h_start DeviceTensors across all 6 commit graphs (2 H2D writes total!)
        c0 = self.seg_groups[SEG_NAMES[0]][f"{SEG_NAMES[0]}_commit_w{width}"]
        acc_dev = c0.get_dev_in("accept_idx")
        hst_dev = c0.get_dev_in("h_start")
        for seg_name in SEG_NAMES[1:]:
            cm = self.seg_groups[seg_name][f"{seg_name}_commit_w{width}"]
            cm.set_dev("accept_idx", acc_dev)
            cm.set_dev("h_start", hst_dev)
        tcm.set_dev("accept_idx", acc_dev)
        tcm.set_dev("h_start", hst_dev)

        self._wire_zero_copy_links(width)
        self._tw_loaded[width] = True

    def _wire_zero_copy_links(self, seq: int):
        s = f"t{seq}"
        for prev_seg, next_seg in zip(SEG_NAMES[:-1], SEG_NAMES[1:], strict=True):
            gp = self.seg_groups[prev_seg][f"{prev_seg}_{s}"]
            gn = self.seg_groups[next_seg][f"{next_seg}_{s}"]
            for xk in STREAM_KEYS:
                gn.set_dev(xk, gp.get_dev_out(xk))
        glast = self.seg_groups[SEG_NAMES[-1]][f"{SEG_NAMES[-1]}_{s}"]
        b36 = self.tail[f"b36_body_{s}"]
        b36f = self.tail[f"b36_fin_b37_route_{s}"]
        b37 = self.tail[f"b37_body_{s}"]
        th = self.tail[f"tail_head_{s}"]
        for xk in STREAM_KEYS:
            b36.set_dev(xk, glast.get_dev_out(xk))
            b36f.set_dev(xk, b36.get_dev_out(xk))
            b37.set_dev(xk, b36f.get_dev_out(xk))
            th.set_dev(xk, b37.get_dev_out(xk))
        b36f.set_dev("shared", b36.get_dev_out("shared"))
        th.set_dev("shared", b37.get_dev_out("shared"))
        val_dev = self.seg_groups[SEG_NAMES[0]][f"{SEG_NAMES[0]}_{s}"].get_dev_in("valid")
        cur_dev = self.seg_groups[SEG_NAMES[0]][f"{SEG_NAMES[0]}_{s}"].get_dev_in("current")
        for seg_name in SEG_NAMES[1:]:
            gn = self.seg_groups[seg_name][f"{seg_name}_{s}"]
            gn.set_dev("valid", val_dev)
            gn.set_dev("current", cur_dev)
        b36.set_dev("valid", val_dev)
        b36.set_dev("current", cur_dev)

    def _setup_t1_pingpong(self):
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
        for g1, names in self._pp_graphs:
            for k in names:
                self._pp_bufs[k] = (g1.get_dev_in(k), g1.get_dev_out(k))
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

    def _sync_t1_state_to_tw(self, width: int):
        p = self._pp_parity
        for seg_name, _, _ in SEGMENTS:
            gw = self.seg_groups[seg_name][f"{seg_name}_t{width}"]
            for bi in self.seg_gdp_ids[seg_name]:
                gw.set_dev(f"h{bi}", self._pp_bufs[f"h{bi}"][p])
                gw.set_dev(f"s{bi}", self._pp_bufs[f"s{bi}"][p])
        self.tail[f"b37_body_t{width}"].set_dev("h37", self._pp_bufs["h37"][p])
        self.tail[f"b37_body_t{width}"].set_dev("s37", self._pp_bufs["s37"][p])
        thw = self.tail[f"tail_head_t{width}"]
        for k in ("h38", "s38", "h39", "s39"):
            thw.set_dev(k, self._pp_bufs[k][p])

    def _commit_tw_state_on_device(self, width: int, accepted: int):
        """100% on-device zero-weight DynamicSlice commit across all 32 GDP layers (~1.8 ms total!)."""
        self._acc_arr[0] = accepted - 1
        self._hst_arr[0] = accepted
        c0 = self.seg_groups[SEG_NAMES[0]][f"{SEG_NAMES[0]}_commit_w{width}"]
        c0.set_np("accept_idx", self._acc_arr)
        c0.set_np("h_start", self._hst_arr)
        c0.model.run()
        for seg_name in SEG_NAMES[1:]:
            self.seg_groups[seg_name][f"{seg_name}_commit_w{width}"].model.run()
        self.tail[f"tail_commit_w{width}"].model.run()
        self._apply_t1_pingpong(0)

    def _init_dflash_rope(self):
        inv = 1.0 / (DFLASH_ROPE_THETA ** (np.arange(0, DFLASH_HEAD_DIM, 2, dtype=np.float32) / DFLASH_HEAD_DIM))
        pos = np.arange(0, DFLASH_TOTAL + 64, dtype=np.float32)[:, None]
        ang = pos * inv[None, :]
        self._df_cos_all = np.concatenate([np.cos(ang), np.cos(ang)], axis=-1).astype(np.float16)
        self._df_sin_all = np.concatenate([np.sin(ang), np.sin(ang)], axis=-1).astype(np.float16)
        self.df_hist = np.zeros((1, DFLASH_CONTEXT, DIM), dtype=np.float16)
        self.df_len = 0

    def _dflash_rope_for(self, n_ctx: int) -> tuple[np.ndarray, np.ndarray]:
        cos = np.zeros((1, 1, DFLASH_TOTAL, DFLASH_HEAD_DIM), dtype=np.float16)
        sin = np.zeros((1, 1, DFLASH_TOTAL, DFLASH_HEAD_DIM), dtype=np.float16)
        if n_ctx > 0:
            cos[0, 0, :n_ctx] = self._df_cos_all[:n_ctx]
            sin[0, 0, :n_ctx] = self._df_sin_all[:n_ctx]
        cos[0, 0, DFLASH_CONTEXT:] = self._df_cos_all[n_ctx : n_ctx + DFLASH_BLOCK]
        sin[0, 0, DFLASH_CONTEXT:] = self._df_sin_all[n_ctx : n_ctx + DFLASH_BLOCK]
        return cos, sin

    def reset(self):
        self._apply_t1_pingpong(0)
        for seg_name, _, _ in SEGMENTS:
            self.seg_groups[seg_name][f"{seg_name}_t1"].zero_all()
        self.tail["b36_body_t1"].zero_all()
        self.tail["b37_body_t1"].zero_all()
        self.tail["tail_head_t1"].zero_all()
        self.seg_groups[SEG_NAMES[0]][f"{SEG_NAMES[0]}_t1"].set_np("current", np.ones((1,), dtype=np.int32))
        for dc in self.dsa_caches.values():
            dc.reset()
        if self.use_dflash2:
            self.df_hist.fill(0)
            self.df_len = 0
        if self.mtp_cache is not None:
            self.mtp_cache.reset()
        self.pos = 0

    def _embed_x_np(self, token_ids: list[int]) -> np.ndarray:
        seq = len(token_ids)
        out = self._x_bufs[seq]
        if seq == 1:
            out[0, 0, :] = self.embed_f16[token_ids[0]]
        else:
            out[0, :, :] = self.embed_f16[token_ids]
        return out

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
        """Roofline v3 T=1 decode: zero-copy (x0,x1,x2) chaining + zero-GIL C async MXFP4."""
        if self.pos >= DSA_TOPK and self.has_sparse:
            return self._forward_t1_sparse(token_id, need_taps=need_taps)

        self._val_arr[0] = self.pos
        x_in = self._embed_x_np([token_id])

        # 1. seg_0 -> seg_1 -> seg_2 -> seg_3 -> prewake -> seg_4 (all zero-copy on-device!)
        g0 = self.seg_groups[SEG_NAMES[0]][f"{SEG_NAMES[0]}_t1"]
        g0.set_np("x0", x_in)
        g0.set_np("x1", x_in)
        g0.set_np("x2", x_in)
        g0.set_np("valid", self._val_arr)
        g0.model.run()

        for seg_name in SEG_NAMES[1:-1]:
            self.seg_groups[seg_name][f"{seg_name}_t1"].model.run()

        self.cpu_moe.prewake_delayed(5200, 400, 3500)
        g_last = self.seg_groups[SEG_NAMES[-1]][f"{SEG_NAMES[-1]}_t1"]
        g_last.model.run()

        # 2. Overlap 1: b36 MXFP4 MoE on 7 big-core C workers || b36_body on NPU (main thread cpu0)
        sc36 = g_last.get_np("scores_36")
        lat36 = g_last.get_np("latent_36")
        b36_body = self.tail["b36_body_t1"]
        self.cpu_moe.submit_async(36, sc36, lat36, stay_hot_us=2500)
        b36_body.model.run()
        routed_36 = self.cpu_moe.wait_async()

        # 3. Bridge: b36 finish + b37 route (7 big cores spin hot across 0.3 ms!)
        b36_fin = self.tail["b36_fin_b37_route_t1"]
        b36_fin.set_np("routed_latent", routed_36)
        b36_fin.model.run()

        # 4. Overlap 2: b37 MXFP4 MoE on 7 hot big-core C workers || b37_body on NPU (main thread cpu0)
        sc37 = b36_fin.get_np("scores_37")
        lat37 = b36_fin.get_np("latent_37")
        b37_body = self.tail["b37_body_t1"]
        self.cpu_moe.submit_async(37, sc37, lat37, stay_hot_us=0)
        b37_body.model.run()
        routed_37 = self.cpu_moe.wait_async()

        # 5. Tail + Dense b38,b39 (W4+LUT) + HeadSplit2; inline 15 us NEON DSA KV quant for T=1
        th = self.tail["tail_head_t1"]
        th.set_np("routed_latent", routed_37)
        th.model.run()
        next_tok = int(th.get_np("tokens").reshape(-1)[0])
        if self.track_long_ctx:
            qfn = self.cpu_moe.lib.dsa_quant_packed_fp16
            for seg_name in SEG_NAMES:
                gs = self.seg_groups[seg_name][f"{seg_name}_t1"]
                for bi in self.seg_dsa_ids[seg_name]:
                    self.dsa_caches[bi].append_packed_np(gs.get_np(f"kv{bi}")[0], qfn)
            self.dsa_caches[36].append_packed_np(b36_body.get_np("kv36")[0], qfn)

        self._apply_t1_pingpong(1 - self._pp_parity)
        self.pos += 1
        hidden = th.get_np("hidden") if self.use_mtp else None
        feat = None
        if need_taps and self.use_dflash2:
            taps = np.concatenate(
                [self.seg_groups[TAP_OWNER[t]][f"{TAP_OWNER[t]}_t1"].get_np(f"tap_{t}") for t in (0, 10, 19, 29)]
                + [th.get_np("tap_39")],
                axis=-1,
            )
            fc = self.dflash_fc["dflash2_fc_t1"]
            fc.set_np("taps", np.ascontiguousarray(taps))
            fc.model.run()
            feat = fc.get_np("features")
        return next_tok, hidden, feat

    def _forward_t1_sparse(self, token_id: int, *, need_taps: bool = False) -> tuple[int, np.ndarray | None, np.ndarray | None]:
        """1M-context (pos > 2048) shared-weight sparse-DSA T=1 path with Lightning Indexer top-2048."""
        self._ensure_sparse_loaded()
        p = self._pp_parity
        x_devs = None
        x_np = self._embed_x_np([token_id])
        tap_map: dict[int, np.ndarray] = {}

        for seg_name, _, _ in SEGMENTS:
            grp = self.seg_groups[seg_name]
            dsa_list = self.seg_dsa_ids[seg_name]
            n_sub = len(dsa_list) + 1
            prev_routed = prev_q = prev_ks = prev_vs = prev_mask = None
            for sub_idx in range(n_sub):
                g = grp[f"{seg_name}_sp{sub_idx}_t1"]
                if x_devs is not None:
                    for xk, xd in zip(STREAM_KEYS, x_devs, strict=True):
                        g.set_dev(xk, xd)
                else:
                    for xk in STREAM_KEYS:
                        g.set_np(xk, x_np)
                if prev_routed is not None:
                    g.set_dev("routed_out", prev_routed)
                    g.set_dev("q", prev_q)
                    g.set_np("ks", prev_ks)
                    g.set_np("vs", prev_vs)
                    g.set_np("mask", prev_mask)
                for k in list(g.in_map.keys()):
                    if k in self._pp_bufs:
                        g.set_dev(k, self._pp_bufs[k][p])
                        g.set_dev_out(k, self._pp_bufs[k][1 - p])
                g.run_sync()
                x_devs = tuple(g.get_dev_out(xk) for xk in STREAM_KEYS)
                for t_idx in DFLASH_TAPS:
                    if f"tap_{t_idx}" in g.out_map and need_taps:
                        tap_map[t_idx] = g.get_np(f"tap_{t_idx}")
                if sub_idx < len(dsa_list):
                    bi = dsa_list[sub_idx]
                    dc = self.dsa_caches[bi]
                    dc.append_packed_np(g.get_np("kv_kidx")[0], self.cpu_moe.lib.dsa_quant_packed_fp16)
                    q_idx = torch.from_numpy(g.get_np("q_idx")[0, 0]).view(DSA_IDX_HEADS, DSA_IDX_DIM)
                    w_idx = torch.from_numpy(g.get_np("w_idx")[0, 0])
                    prev_ks, prev_vs, prev_mask = dc.select_sparse(q_idx, w_idx, dc.pos)
                    prev_routed = g.get_dev_out("routed_out")
                    prev_q = g.get_dev_out("q")
                else:
                    prev_routed = None

        g_last = self.seg_groups[SEG_NAMES[-1]][f"{SEG_NAMES[-1]}_sp{len(self.seg_dsa_ids[SEG_NAMES[-1]])}_t1"]
        sc36 = g_last.get_np("scores_36")
        lat36 = g_last.get_np("latent_36")

        b36_pre = self.tail["b36_sp_pre_t1"]
        for xk, xd in zip(STREAM_KEYS, x_devs, strict=True):
            b36_pre.set_dev(xk, xd)
        self.cpu_moe.submit_async(36, sc36, lat36, stay_hot_us=2500)
        b36_pre.model.run()
        routed_36 = self.cpu_moe.wait_async()

        dc36 = self.dsa_caches[36]
        dc36.append_packed_np(b36_pre.get_np("kv_kidx")[0], self.cpu_moe.lib.dsa_quant_packed_fp16)
        q_idx36 = torch.from_numpy(b36_pre.get_np("q_idx")[0, 0]).view(DSA_IDX_HEADS, DSA_IDX_DIM)
        w_idx36 = torch.from_numpy(b36_pre.get_np("w_idx")[0, 0])
        ks36, vs36, mask36 = dc36.select_sparse(q_idx36, w_idx36, dc36.pos)

        b36_post = self.tail["b36_sp_post_t1"]
        for xk, xd in zip(STREAM_KEYS, x_devs, strict=True):
            b36_post.set_dev(xk, xd)
        b36_post.set_dev("q", b36_pre.get_dev_out("q"))
        b36_post.set_np("ks", ks36)
        b36_post.set_np("vs", vs36)
        b36_post.set_np("mask", mask36)
        b36_post.run_sync()

        b36_fin = self.tail["b36_fin_b37_route_t1"]
        for xk in STREAM_KEYS:
            b36_fin.set_dev(xk, b36_post.get_dev_out(xk))
        b36_fin.set_dev("shared", b36_post.get_dev_out("shared"))
        b36_fin.set_np("routed_latent", routed_36)
        b36_fin.run_sync()

        sc37 = b36_fin.get_np("scores_37")
        lat37 = b36_fin.get_np("latent_37")
        b37_body = self.tail["b37_body_t1"]
        self.cpu_moe.submit_async(37, sc37, lat37, stay_hot_us=0)
        b37_body.model.run()
        routed_37 = self.cpu_moe.wait_async()

        th = self.tail["tail_head_t1"]
        th.set_np("routed_latent", routed_37)
        th.run_sync()
        next_tok = int(th.get_np("tokens").reshape(-1)[0])

        for xk in STREAM_KEYS:
            b36_fin.set_dev(xk, self.tail["b36_body_t1"].get_dev_out(xk))
        b36_fin.set_dev("shared", self.tail["b36_body_t1"].get_dev_out("shared"))
        self._apply_t1_pingpong(1 - p)
        self.pos += 1

        hidden = th.get_np("hidden") if self.use_mtp else None
        feat = None
        if need_taps and self.use_dflash2:
            tap_map[39] = th.get_np("tap_39")
            taps = np.concatenate([tap_map[i] for i in DFLASH_TAPS], axis=-1)
            fc = self.dflash_fc["dflash2_fc_t1"]
            fc.set_np("taps", np.ascontiguousarray(taps))
            fc.model.run()
            feat = fc.get_np("features")
        return next_tok, hidden, feat

    def forward_tw(
        self, width: int, token_ids: list[int], *, valid_n: int | None = None, need_taps: bool = True
    ) -> tuple[list[int], np.ndarray | None, np.ndarray | None]:
        """Odd-width batched forward (T=3 or T=7) for fast prefill & lossless DFlash2 verification."""
        self._ensure_tw_loaded(width)
        vn = len(token_ids) if valid_n is None else valid_n
        padded = token_ids + [0] * (width - len(token_ids))
        x_in = self._embed_x_np(padded)
        self._sync_t1_state_to_tw(width)
        self._val_arr[0] = self.pos
        self._cur_arr[0] = vn

        g0 = self.seg_groups[SEG_NAMES[0]][f"{SEG_NAMES[0]}_t{width}"]
        g0.set_np("x0", x_in)
        g0.set_np("x1", x_in)
        g0.set_np("x2", x_in)
        g0.set_np("valid", self._val_arr)
        g0.set_np("current", self._cur_arr)
        g0.model.run()

        for seg_name in SEG_NAMES[1:-1]:
            self.seg_groups[seg_name][f"{seg_name}_t{width}"].model.run()

        self.cpu_moe.prewake_delayed(8800 if width >= 7 else 5400, 400, 4500)
        g_last = self.seg_groups[SEG_NAMES[-1]][f"{SEG_NAMES[-1]}_t{width}"]
        g_last.model.run()

        sc36 = g_last.get_np("scores_36")
        lat36 = g_last.get_np("latent_36")
        b36_body = self.tail[f"b36_body_t{width}"]
        self.cpu_moe.submit_async(36, sc36, lat36, stay_hot_us=2500)
        b36_body.model.run()
        routed_36 = self.cpu_moe.wait_async()

        b36_fin = self.tail[f"b36_fin_b37_route_t{width}"]
        b36_fin.set_np("routed_latent", routed_36)
        b36_fin.model.run()

        sc37 = b36_fin.get_np("scores_37")
        lat37 = b36_fin.get_np("latent_37")
        b37_body = self.tail[f"b37_body_t{width}"]
        self.cpu_moe.submit_async(37, sc37, lat37, stay_hot_us=0)
        b37_body.model.run()
        routed_37 = self.cpu_moe.wait_async()

        th = self.tail[f"tail_head_t{width}"]
        th.set_np("routed_latent", routed_37)
        th.model.run()

        toks = th.get_np("tokens").reshape(-1).tolist()[:vn]
        hidden = th.get_np("hidden") if self.use_mtp else None
        feat = None
        if need_taps and self.use_dflash2:
            taps = np.concatenate(
                [self.seg_groups[TAP_OWNER[t]][f"{TAP_OWNER[t]}_t{width}"].get_np(f"tap_{t}") for t in (0, 10, 19, 29)]
                + [th.get_np("tap_39")],
                axis=-1,
            )
            fc = self.dflash_fc[f"dflash2_fc_t{width}"]
            fc.set_np("taps", np.ascontiguousarray(taps))
            fc.model.run()
            feat = fc.get_np("features")
        return [int(x) for x in toks], hidden, feat

    def _commit_tw(self, width: int, accepted: int):
        if self.track_long_ctx:
            kv_items = []
            for seg_name in SEG_NAMES:
                gw = self.seg_groups[seg_name][f"{seg_name}_t{width}"]
                for bi in self.seg_dsa_ids[seg_name]:
                    kv_items.append((self.dsa_caches[bi], gw.get_np(f"kv{bi}")[0, :accepted]))
            kv_items.append((self.dsa_caches[36], self.tail[f"b36_body_t{width}"].get_np("kv36")[0, :accepted]))
            self.cpu_moe.submit_dsa_quant(kv_items)
            self._commit_tw_state_on_device(width, accepted)
            self.cpu_moe.wait_dsa_quant()
        else:
            self._commit_tw_state_on_device(width, accepted)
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

    def _draft_dflash2(self, anchor_token: int) -> tuple[list[int], np.ndarray, float]:
        ids = [anchor_token] + [DFLASH_MASK_TOKEN] * (DFLASH_BLOCK - 1)
        x = np.ascontiguousarray(self.embed_f16[ids][None, :, :])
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
        body.model.run()

        dh = self.tail[f"draft_head_128k_t{DRAFT_LEN}"]
        dh.model.run()
        logits = dh.get_np("logits")[0]  # [6, 131072] fp16
        gates = body.get_np("gate")[0]   # [6, 256] fp16
        return self.cpu_moe.select_dflash2_viterbi(anchor_token, logits, gates, self.sel_pred, self.sel_succ)

    def _draft_mtp(self, anchor_token: int, target_hidden: np.ndarray, depth: int = 3) -> list[int]:
        draft: list[int] = []
        cur_tok = anchor_token
        cur_h = np.ascontiguousarray(target_hidden, dtype=np.float16)
        pre_g = self.mtp_pre["mtp_pre"]
        post_g = self.mtp_post["mtp_post"]
        dh = self.tail["draft_head_t1"]
        for _ in range(depth):
            emb = np.ascontiguousarray(self.embed_f16[[cur_tok]][None, :, :])
            past_before = self.mtp_cache.pos
            pre_g.set_np("embed", emb)
            pre_g.set_np("hidden", cur_h)
            pre_g.run_sync()
            self.mtp_cache.append_packed_np(pre_g.get_np("kv_kidx")[0], self.cpu_moe.lib.dsa_quant_packed_fp16)
            if self.mtp_cache.pos <= DSA_TOPK:
                n = self.mtp_cache.pos
                ks = np.zeros((1, 1, DSA_TOPK, HEAD_DIM), dtype=np.float16)
                vs = np.zeros((1, 1, DSA_TOPK, HEAD_DIM), dtype=np.float16)
                ks[0, 0, :n] = self.mtp_cache._dequant_kv(self.mtp_cache.k_q[:n], self.mtp_cache.k_s[:n]).numpy()
                vs[0, 0, :n] = self.mtp_cache._dequant_kv(self.mtp_cache.v_q[:n], self.mtp_cache.v_s[:n]).numpy()
                mask = np.full((1, 1, 1, DSA_TOPK), -65504.0, dtype=np.float16)
                mask[0, 0, 0, : past_before + 1] = 0.0
            else:
                q_idx = torch.from_numpy(pre_g.get_np("q_idx")[0, 0]).view(DSA_IDX_HEADS, DSA_IDX_DIM)
                w_idx = torch.from_numpy(pre_g.get_np("w_idx")[0, 0])
                ks, vs, mask = self.mtp_cache.select_sparse(q_idx, w_idx, self.mtp_cache.pos)
            post_g.set_dev("res", pre_g.get_dev_out("res"))
            post_g.set_dev("routed_out", pre_g.get_dev_out("routed_out"))
            post_g.set_dev("q", pre_g.get_dev_out("q"))
            post_g.set_np("ks", ks)
            post_g.set_np("vs", vs)
            post_g.set_np("mask", mask)
            post_g.run_sync()
            dh.set_dev("hidden", post_g.get_dev_out("hidden"))
            dh.run_sync()
            nxt = int(dh.get_np("tokens").reshape(-1)[0])
            draft.append(nxt)
            cur_tok = nxt
            cur_h = post_g.get_np("res")
        return draft

    def _pick_verify_width(self, probs: np.ndarray, exp_accept: float) -> int:
        if self.verify_width_mode == "7":
            return 7
        if self.verify_width_mode == "3":
            return 3
        # Maximize calibrated expected tok/s between odd verify widths T=3 (79.5 ms) and T=7 (105.5 ms).
        # Never fall back to T=1 after paying ~13 ms to draft: T=3 adds only ~8 ms over T=1 + draft.
        del exp_accept
        p = np.clip(probs.astype(np.float64) * 0.85, 0.0, 1.0)
        e3 = 1.0 + p[0] + p[0] * p[1]
        e7 = e3
        cum = p[0] * p[1]
        for j in range(2, len(p)):
            cum *= p[j]
            e7 += cum
        return 7 if (e7 / 105.5) > (e3 / 79.5) else 3

    def generate(self, prompt: str, *, max_new_tokens: int = 128, system: str | None = None, no_think: bool = False) -> tuple[str, dict]:
        self.reset()
        prompt_ids = self.tok.encode_chat(prompt, system=system, no_think=no_think)
        t_start = time.perf_counter()

        # Prefill: fast T=7 odd-width chunks while pos + 7 <= 2048, T=1 otherwise
        i = 0
        last_tok = prompt_ids[-1]
        last_hidden: np.ndarray | None = None
        while i < len(prompt_ids):
            rem = len(prompt_ids) - i
            if (self._tw_loaded[VERIFY_WIDTH] or rem >= 14) and rem >= VERIFY_WIDTH and (self.pos + VERIFY_WIDTH) <= DSA_TOPK:
                chunk = prompt_ids[i : i + VERIFY_WIDTH]
                toks, hh, feat = self.forward_tw(VERIFY_WIDTH, chunk, valid_n=VERIFY_WIDTH, need_taps=self.use_dflash2)
                self._commit_tw(VERIFY_WIDTH, VERIFY_WIDTH)
                if self.use_dflash2 and feat is not None:
                    self._append_df_features(feat, VERIFY_WIDTH)
                last_tok = toks[-1]
                last_hidden = hh[:, -1:, :] if hh is not None else None
                i += VERIFY_WIDTH
            else:
                last_tok, hh, feat = self.forward_t1(prompt_ids[i], need_taps=self.use_dflash2)
                last_hidden = hh
                if self.use_dflash2 and feat is not None:
                    self._append_df_features(feat, 1)
                i += 1

        t_prefill = time.perf_counter()
        generated = [last_tok]
        rounds = 0
        w_counts = {1: 0, 3: 0, 7: 0}

        if self.use_dflash2:
            while len(generated) < max_new_tokens and generated[-1] != self.tok.eos_id:
                if (self.pos + VERIFY_WIDTH) > DSA_TOPK and self.has_sparse:
                    nxt, _, _ = self.forward_t1(generated[-1], need_taps=False)
                    generated.append(nxt)
                    rounds += 1
                    w_counts[1] += 1
                    continue
                anchor = generated[-1]
                draft_all, probs, exp_acc = self._draft_dflash2(anchor)
                w = self._pick_verify_width(probs, exp_acc)
                if w == 1:
                    nxt, _, feat = self.forward_t1(anchor, need_taps=True)
                    if feat is not None:
                        self._append_df_features(feat, 1)
                    generated.append(nxt)
                    rounds += 1
                    w_counts[1] += 1
                    continue
                draft = draft_all[: w - 1]
                verify_toks, _, feat = self.forward_tw(w, [anchor] + draft, valid_n=w, need_taps=True)
                accepted_draft = 0
                for j in range(len(draft)):
                    if verify_toks[j] == draft[j]:
                        accepted_draft += 1
                    else:
                        break
                bonus = verify_toks[accepted_draft]
                accepted_total = accepted_draft + 1
                self._commit_tw(w, accepted_total)
                if feat is not None:
                    self._append_df_features(feat, accepted_total)
                for tok_id in draft[:accepted_draft] + [bonus]:
                    generated.append(tok_id)
                    if tok_id == self.tok.eos_id or len(generated) >= max_new_tokens:
                        break
                rounds += 1
                w_counts[w] += 1
        elif self.use_mtp:
            while len(generated) < max_new_tokens and generated[-1] != self.tok.eos_id:
                if (self.pos + VERIFY_WIDTH) > DSA_TOPK and self.has_sparse:
                    nxt, hh, _ = self.forward_t1(generated[-1], need_taps=False)
                    last_hidden = hh
                    generated.append(nxt)
                    rounds += 1
                    continue
                anchor = generated[-1]
                past_mtp = self.mtp_cache.pos
                draft = self._draft_mtp(anchor, last_hidden, depth=2)
                verify_toks, vh, _ = self.forward_tw(3, [anchor] + draft, valid_n=3, need_taps=False)
                accepted_draft = 0
                for j in range(len(draft)):
                    if verify_toks[j] == draft[j]:
                        accepted_draft += 1
                    else:
                        break
                bonus = verify_toks[accepted_draft]
                accepted_total = accepted_draft + 1
                self._commit_tw(3, accepted_total)
                self.mtp_cache.rollback(past_mtp + accepted_total)
                last_hidden = vh[:, accepted_draft : accepted_draft + 1, :]
                for tok_id in draft[:accepted_draft] + [bonus]:
                    generated.append(tok_id)
                    if tok_id == self.tok.eos_id or len(generated) >= max_new_tokens:
                        break
                rounds += 1
                w_counts[3] += 1
        else:
            while len(generated) < max_new_tokens and generated[-1] != self.tok.eos_id:
                nxt, _, _ = self.forward_t1(generated[-1], need_taps=False)
                generated.append(nxt)
                rounds += 1
                w_counts[1] += 1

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
            "widths": w_counts,
        }
        return self.tok.decode(generated), stats

    def close(self):
        for g in self.seg_groups.values():
            g.close()
        self.tail.close()
        if self.dflash_fc is not None:
            self.dflash_fc.close()
        if self.dflash_body is not None:
            self.dflash_body.close()
        if self.mtp_pre is not None:
            self.mtp_pre.close()
        if self.mtp_post is not None:
            self.mtp_post.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt", nargs="?", default="What is 17 plus 25?")
    ap.add_argument("--model-dir", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--max-tokens", type=int, default=128)
    ap.add_argument("--context", type=int, default=MAX_CONTEXT)
    ap.add_argument("--dflash2", action="store_true", help="Enable adaptive DFlash2 speculative decoding (default when present)")
    ap.add_argument("--no-dflash2", action="store_true", help="Disable DFlash2 (plain T=1 decode)")
    ap.add_argument("--verify-width", choices=("auto", "3", "7"), default="auto", help="DFlash2 verify width mode")
    ap.add_argument("--mtp", action="store_true", help="Enable native MTP speculative decoding")
    ap.add_argument("--cpu-threads", type=int, default=7)
    ap.add_argument("--no-think", action="store_true", help="Skip thinking preamble for direct answers")
    ap.add_argument("--lines", action="store_true")
    args = ap.parse_args()

    rt = Mistral5NanoRuntime(
        args.model_dir,
        max_ctx=args.context,
        use_dflash2=(not args.no_dflash2) and (not args.mtp),
        use_mtp=args.mtp,
        verify_width=args.verify_width,
        cpu_threads=args.cpu_threads,
    )
    try:
        if args.lines:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                text, stats = rt.generate(line, max_new_tokens=args.max_tokens, no_think=args.no_think)
                print(text, flush=True)
                print(f"[stats] {json.dumps(stats)}", file=sys.stderr, flush=True)
        else:
            text, stats = rt.generate(args.prompt, max_new_tokens=args.max_tokens, no_think=args.no_think)
            print(text)
            print(f"[stats] {json.dumps(stats)}", file=sys.stderr)
    finally:
        rt.close()


if __name__ == "__main__":
    main()
