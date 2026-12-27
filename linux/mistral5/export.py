"""Roofline v3 super-graph exporter for Mistral 5 Nano (NemoChonk-Nano-95B-A7B) + DFlash2 + optional MTP.

Architecture for Houmo XH2A (47.875 GiB NPU DDR) + 8x Cortex-A720 (Host MXFP4 + NEON Viterbi):
  - 5 balanced NPU super-graphs (seg_0..seg_4, blocks 0..35, 26 resident W4A8 SSFP4 MoE layers, ~43.6 GiB):
    zero-RVV pre-baked WideRead/WideWrite over 64-aligned (s0, s1, s2), (1, 3, 16896) qkv_hist, fused W4
    wqkv_gate_db, hardware NL+LUTs, native RMSNorm(64), W4+LUT Dense/Shared FFNs, opt_level=3 for T=1/T=3,
    odd verify widths T=3 & T=7 (2x-2.5x faster MoE than even widths on XH2A), per-segment zero-weight
    on-device GDP commit graphs, and shared-weight 1M-context sparse-DSA graphs.
  - seg_tail (blocks 36..39 + HeadSplit2 W4A8 lm_head + zero-DDR 128K draft_head_128k_t6, ~0.75 GiB):
    blocks 36 & 37 routed MXFP4 experts (3.00 GiB native packed MXFP4 in Host RAM) run on 7 Cortex-A720
    big cores via libmxfp4_moe.so overlapped with NPU b36_body & b37_body.
  - DFlash2 5-layer drafter with fused CandidateSelector hidden_projection (~0.41 GiB NPU) + 128K FP16
    selector codebooks (128 MiB Host RAM) for parallel NEON TopK(32) + Viterbi DP.
"""

from __future__ import annotations

import argparse
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch
from safetensors import safe_open
from safetensors.torch import save_file

import tiiny_ir as tir
from tiiny_craft import (
    DynamicSlice,
    FlashAttention,
    GDRRecurrentScan,
    GroupMatMul,
    Normalization,
    RoPE,
    Tensor,
    TopK,
    add,
    argmax,
    concat,
    exp,
    matmul,
    mul,
    nn,
    reshape,
    sigmoid,
    silu,
    softmax,
    transpose,
)
from tiiny_craft.ops._lut import _moe_table
from tiiny_craft.ops.activation import lut_activation
from tiiny_craft.ops.tensor import Slice
from tiiny_craft.weights.ssfp import SSFPExpertWeights
from tiiny_export.exporters.common.craft import CachePorts, kv_cache_ports
from tiiny_export.exporters.common.craft.llm import default_llm_build_options
from tiiny_export.exporters.common.craft.pipeline import (
    CraftExportPipeline,
    CraftGraphSpec,
)

from .spec import (
    CLAMP_SCALE,
    DFLASH_BLOCK,
    DFLASH_CONV_GROUP,
    DFLASH_CONV_K,
    DFLASH_EPS,
    DFLASH_HEAD_DIM,
    DFLASH_HEADS,
    DFLASH_INTERMEDIATE,
    DFLASH_KV_HEADS,
    DFLASH_LAYERS,
    DFLASH_NO_ROPE_LAYERS,
    DFLASH_SELECTOR_RANK,
    DFLASH_TAPS,
    DIM,
    DSA_IDX_DIM,
    DSA_IDX_EPS,
    DSA_IDX_HEADS,
    DSA_IDX_WEIGHT_SCALE,
    DSA_TOPK,
    GDP_HEADS,
    GDP_HOUSEHOLDER,
    GDP_K_DIM,
    GDP_K_WIDTH,
    GDP_OUT_WIDTH,
    GDP_Q_WIDTH,
    GDP_V_DIM,
    GDP_V_WIDTH,
    HEAD_DIM,
    HIDDEN_DIM,
    MOE_EXPERTS,
    MOE_HIDDEN,
    MOE_LATENT,
    MOE_ROUTED_SCALE,
    MOE_TOPK,
    N_HEADS,
    NORM_EPS,
    VOCAB_SIZE,
    WIDE_MAX_FORGET,
    BlockSpec,
    build_block_specs,
    unpack_mxfp4,
    validate_checkpoint,
    validate_dflash2,
)

DFLASH_CONTEXT = 176
DFLASH_TOTAL = DFLASH_CONTEXT + DFLASH_BLOCK  # 192
VERIFY_WIDTHS = (3, 7)
VERIFY_WIDTH = 7  # Primary odd verify/prefill width (2.55x faster MoE than T=8 on XH2A)
DRAFT_LEN = VERIFY_WIDTH - 1  # 6 draft positions
HALF_VOCAB = VOCAB_SIZE // 2  # 131072 (shared zero-DDR shortlist = HeadSplit2.h0)

QKV_WIDTH = GDP_Q_WIDTH + GDP_K_WIDTH + GDP_V_WIDTH  # 16896
QKV_GATE_WIDTH = QKV_WIDTH + GDP_OUT_WIDTH           # 18432
DECAY_BETA_WIDTH = GDP_HEADS + GDP_HEADS * GDP_HOUSEHOLDER  # 96
DECAY_BETA_PAD = 128  # 64-aligned padding for fused wqkv_gate_db
QKV_GATE_DB_WIDTH = QKV_GATE_WIDTH + DECAY_BETA_PAD  # 18560
DSA_QKV_WIDTH = (N_HEADS + 2) * HEAD_DIM             # 4608

# 5 balanced segments across blocks 0..35 (26 resident MoE, 7 DSA, 29 GDP; seg_4 ~5.6ms < 10ms prewake)
SEGMENTS: list[tuple[str, list[int], bool]] = [
    ("seg_0", list(range(0, 9)), False),    # 5 MoE, 2 Dense, 2 DSA, 7 GDP, tap 0  (~8.5 GB)
    ("seg_1", list(range(9, 16)), False),   # 6 MoE, 1 DSA, 6 GDP, tap 10          (~10.0 GB)
    ("seg_2", list(range(16, 23)), False),  # 5 MoE, 2 DSA, 5 GDP, tap 19          (~8.4 GB)
    ("seg_3", list(range(23, 30)), False),  # 6 MoE, 1 DSA, 6 GDP, tap 29          (~10.0 GB)
    ("seg_4", list(range(30, 36)), True),   # 4 MoE, 1 DSA, 5 GDP + b36_route      (~6.7 GB)
]
CPU_MOE_BLOCKS = (36, 37)


def _llm_opts(num_layers: int, jobs: int, *, opt_level: int = 3, flash_attention: int = 2) -> tir.BuildOptions:
    del num_layers
    return default_llm_build_options(
        num_layers=20,
        cache_hmfp=True,
        jobs=jobs,
        flash_attention=flash_attention,
        opt_level=opt_level,
        subgraph_level=0,
        intrinsic_mode=True,
        loop_layout=None,
    )


def clamped_relu2_lut() -> Tensor:
    return _moe_table(lambda x: np.maximum(CLAMP_SCALE * np.tanh(x / CLAMP_SCALE), 0.0) ** 2)


def lut_clamped_relu2(x: Tensor) -> Tensor:
    return lut_activation(x, clamped_relu2_lut(), kind="silu")


def lut_silu(x: Tensor) -> Tensor:
    return lut_activation(x, _moe_table(lambda v: v / (1.0 + np.exp(-v))), kind="silu")


def lut_sigmoid(x: Tensor) -> Tensor:
    return lut_activation(x, _moe_table(lambda v: 1.0 / (1.0 + np.exp(-v))), kind="sigmoid")


def lut_softplus(x: Tensor) -> Tensor:
    return lut_activation(
        x,
        _moe_table(lambda v: np.log1p(np.exp(np.minimum(v, 20.0))) + np.maximum(v - 20.0, 0.0)),
        kind="softplus",
    )


def _wide_read_weights(read_logit: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    w = torch.sigmoid(read_logit.float()).to(torch.float16)
    return tuple(torch.full((1, 1, DIM), float(w[i]), dtype=torch.float16) for i in range(3))


def _wide_write_weights(
    write_logit: torch.Tensor, retention_logit: torch.Tensor
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    w = (2.0 * torch.sigmoid(write_logit.float())).to(torch.float16)
    r = (1.0 - WIDE_MAX_FORGET * torch.sigmoid(-retention_logit.float())).to(torch.float16)
    return (
        torch.full((1, 1, DIM), float(w[0]), dtype=torch.float16),
        torch.full((1, 1, DIM), float(w[1]), dtype=torch.float16),
        torch.full((1, 1, DIM), float(w[2]), dtype=torch.float16),
        torch.full((1, 1, DIM), float(r[0]), dtype=torch.float16),
        torch.full((1, 1, DIM), float(r[1]), dtype=torch.float16),
        torch.full((1, 1, DIM), float(r[2]), dtype=torch.float16),
    )


def _put_read(out: dict[str, torch.Tensor], key_prefix: str, read_logit: torch.Tensor):
    w0, w1, w2 = _wide_read_weights(read_logit)
    out[f"{key_prefix}.w0"] = w0
    out[f"{key_prefix}.w1"] = w1
    out[f"{key_prefix}.w2"] = w2


def _put_write(out: dict[str, torch.Tensor], key_prefix: str, write_logit: torch.Tensor, retention_logit: torch.Tensor):
    w0, w1, w2, r0, r1, r2 = _wide_write_weights(write_logit, retention_logit)
    out[f"{key_prefix}.w0"] = w0
    out[f"{key_prefix}.w1"] = w1
    out[f"{key_prefix}.w2"] = w2
    out[f"{key_prefix}.r0"] = r0
    out[f"{key_prefix}.r1"] = r1
    out[f"{key_prefix}.r2"] = r2


class ClampedReLU2MoE(nn.MoE):
    """512-expert ungated W4A8 Latent MoE with exact clamped_relu2(16.0) LUT."""

    def forward(
        self, hidden: Tensor, probabilities: Tensor, *, selected_experts: Tensor | None = None
    ) -> Tensor:
        parameters = SSFPExpertWeights(self.up.operands(), self.down.operands(), None)
        return self._operator(
            hidden,
            probabilities,
            parameters,
            selected_experts=selected_experts,
            activation_table=clamped_relu2_lut(),
        )


class WideReadV3(nn.Module):
    """Pre-baked 64-aligned wide residual reader over 3 separate (1, T, 3072) streams."""

    def __init__(self):
        self.w0 = nn.Parameter((1, 1, DIM))
        self.w1 = nn.Parameter((1, 1, DIM))
        self.w2 = nn.Parameter((1, 1, DIM))

    def forward(self, s0: Tensor, s1: Tensor, s2: Tensor) -> Tensor:
        return add(add(mul(s0, self.w0.value()), mul(s1, self.w1.value())), mul(s2, self.w2.value()))


class WideWriteV3(nn.Module):
    """Pre-baked 64-aligned wide residual writer over 3 separate (1, T, 3072) streams."""

    def __init__(self):
        self.w0 = nn.Parameter((1, 1, DIM))
        self.w1 = nn.Parameter((1, 1, DIM))
        self.w2 = nn.Parameter((1, 1, DIM))
        self.r0 = nn.Parameter((1, 1, DIM))
        self.r1 = nn.Parameter((1, 1, DIM))
        self.r2 = nn.Parameter((1, 1, DIM))

    def forward(self, s0: Tensor, s1: Tensor, s2: Tensor, upd: Tensor) -> tuple[Tensor, Tensor, Tensor]:
        return (
            add(mul(s0, self.r0.value()), mul(upd, self.w0.value())),
            add(mul(s1, self.r1.value()), mul(upd, self.w1.value())),
            add(mul(s2, self.r2.value()), mul(upd, self.w2.value())),
        )


class DenseFFNSublayer(nn.Module):
    def __init__(self, hidden: int, bits: int = 4):
        self.w1 = nn.Linear(DIM, hidden, bits=bits, bias=False)
        self.w2 = nn.Linear(hidden, DIM, bits=bits, bias=False)

    def forward(self, x: Tensor) -> Tensor:
        return self.w2(lut_clamped_relu2(self.w1(x)))


class FusedGDPSublayerV3(nn.Module):
    """Zero-RVV GDP: fused W4 wqkv_gate_db, (1,3,16896) qkv_hist, hardware LUTs, native RMSNorm(64)."""

    def __init__(self, seq: int, bits: int = 4):
        self.seq = seq
        self.wqkv_gate_db = nn.Linear(DIM, QKV_GATE_DB_WIDTH, bits=bits, bias=False)
        self.wo = nn.Linear(GDP_OUT_WIDTH, DIM, bits=bits, bias=False)
        self.qkv_conv = nn.Parameter((4, QKV_WIDTH))
        self.neg_A_exp = nn.Parameter((GDP_HEADS,))
        self.dt_bias = nn.Parameter((GDP_HEADS,))
        self.o_norm_unit = nn.RMSNorm(GDP_V_DIM, eps=NORM_EPS)
        self.o_norm_w = nn.Parameter((1, 1, GDP_HEADS, GDP_V_DIM))
        self.norm_l2 = Normalization(p=2, dim=-1, eps=1e-6)
        self.scan = GDRRecurrentScan()

    def forward(self, x: Tensor, qkv_hist: Tensor, state: Tensor):
        t = self.seq
        allp = self.wqkv_gate_db(x)
        qkv = Slice(2, 0, QKV_WIDTH)(allp)
        gate = Slice(2, QKV_WIDTH, QKV_GATE_WIDTH)(allp)
        decay_logit = Slice(2, QKV_GATE_WIDTH, QKV_GATE_WIDTH + GDP_HEADS)(allp)
        beta_logit = Slice(2, QKV_GATE_WIDTH + GDP_HEADS, QKV_GATE_WIDTH + DECAY_BETA_WIDTH)(allp)

        # Contiguous (1, 3+t, 16896) causal conv4 along axis 1 (fast axis 16896 = 264*64, zero transposes)
        w = self.qkv_conv.value()
        win = concat((qkv_hist, qkv), dim=1)
        c = mul(Slice(1, 0, t)(win), reshape(Slice(0, 0, 1)(w), (1, 1, QKV_WIDTH)))
        for i in range(1, 4):
            c = add(c, mul(Slice(1, i, i + t)(win), reshape(Slice(0, i, i + 1)(w), (1, 1, QKV_WIDTH))))
        qkv_act = lut_silu(c)
        hist_out = win if t > 1 else Slice(1, 1, 4)(win)

        q_raw = Slice(2, 0, GDP_Q_WIDTH)(qkv_act)
        k_raw = Slice(2, GDP_Q_WIDTH, GDP_Q_WIDTH + GDP_K_WIDTH)(qkv_act)
        v_raw = Slice(2, GDP_Q_WIDTH + GDP_K_WIDTH, QKV_WIDTH)(qkv_act)

        s = state
        if t == 1:
            q = mul(self.norm_l2(reshape(q_raw, (1, GDP_HEADS, 1, GDP_K_DIM))), GDP_K_DIM**-0.5)
            k4 = self.norm_l2(reshape(k_raw, (1, GDP_HEADS, GDP_HOUSEHOLDER, GDP_K_DIM)))
            v4 = reshape(v_raw, (1, GDP_HEADS, GDP_HOUSEHOLDER, GDP_V_DIM))
            b4 = lut_sigmoid(reshape(beta_logit, (1, GDP_HEADS, GDP_HOUSEHOLDER)))
            g0 = mul(
                reshape(self.neg_A_exp.value(), (1, GDP_HEADS, 1)),
                lut_softplus(add(reshape(decay_logit, (1, GDP_HEADS, 1)), reshape(self.dt_bias.value(), (1, GDP_HEADS, 1)))),
            )
            g_zero = mul(g0, 0.0)
            for step in range(GDP_HOUSEHOLDER):
                s = self.scan(
                    q,
                    Slice(2, step, step + 1)(k4),
                    Slice(2, step, step + 1)(v4),
                    g0 if step == 0 else g_zero,
                    Slice(2, step, step + 1)(b4),
                    s,
                )
            core = transpose(matmul(q, s), (0, 2, 1, 3))
            snaps = None
        else:
            q = mul(self.norm_l2(reshape(q_raw, (1, t, GDP_HEADS, GDP_K_DIM))), GDP_K_DIM**-0.5)
            k = self.norm_l2(reshape(k_raw, (1, t, GDP_HEADS, GDP_HOUSEHOLDER, GDP_K_DIM)))
            v = reshape(v_raw, (1, t, GDP_HEADS, GDP_HOUSEHOLDER, GDP_V_DIM))
            beta = lut_sigmoid(reshape(beta_logit, (1, t, GDP_HEADS, GDP_HOUSEHOLDER)))
            g_all = mul(
                reshape(self.neg_A_exp.value(), (1, 1, GDP_HEADS)),
                lut_softplus(add(decay_logit, reshape(self.dt_bias.value(), (1, 1, GDP_HEADS)))),
            )
            cores = []
            snap_list = []
            for ti in range(t):
                q_ti = transpose(reshape(Slice(1, ti, ti + 1)(q), (1, 1, GDP_HEADS, GDP_K_DIM)), (0, 2, 1, 3))
                k_ti = reshape(Slice(1, ti, ti + 1)(k), (1, GDP_HEADS, GDP_HOUSEHOLDER, GDP_K_DIM))
                v_ti = reshape(Slice(1, ti, ti + 1)(v), (1, GDP_HEADS, GDP_HOUSEHOLDER, GDP_V_DIM))
                b_ti = reshape(Slice(1, ti, ti + 1)(beta), (1, GDP_HEADS, GDP_HOUSEHOLDER))
                g0 = transpose(Slice(1, ti, ti + 1)(g_all), (0, 2, 1))
                g_zero = mul(g0, 0.0)
                for step in range(GDP_HOUSEHOLDER):
                    s = self.scan(
                        q_ti,
                        Slice(2, step, step + 1)(k_ti),
                        Slice(2, step, step + 1)(v_ti),
                        g0 if step == 0 else g_zero,
                        Slice(2, step, step + 1)(b_ti),
                        s,
                    )
                cores.append(transpose(matmul(q_ti, s), (0, 2, 1, 3)))
                snap_list.append(reshape(s, (1, 1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)))
            core = concat(tuple(cores), dim=1)
            snaps = concat(tuple(snap_list), dim=1)

        gated = mul(core, lut_silu(reshape(gate, (1, t, GDP_HEADS, GDP_V_DIM))))
        normed = mul(self.o_norm_unit(gated), self.o_norm_w.value())
        return self.wo(reshape(normed, (1, t, GDP_OUT_WIDTH))), hist_out, s, snaps


class GDPCommitLayer(nn.Model):
    """Zero-weight on-device DynamicSlice commit for 1 GDP layer (h [1,3+W,16896], s [1,W,24,128,64])."""

    def __init__(self, width: int):
        self.width = width
        self.s_slice = DynamicSlice(1, 1)
        self.h_slice = DynamicSlice(3, 1)

    def forward(
        self, h_all: Tensor, s_all: Tensor, accept_idx: Tensor, h_start: Tensor
    ) -> tuple[Tensor, Tensor]:
        h_out = self.h_slice(h_all, h_start)
        s_out = reshape(self.s_slice(s_all, accept_idx), (1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM))
        return h_out, s_out


class FusedRoutedMoE(nn.Module):
    """Merged gate_down (W8A8) + 512-expert W4A8 ClampedReLU2MoE + expert_norm + up (W8A8)."""

    def __init__(self):
        self.gate_down = nn.Linear(DIM, MOE_EXPERTS + MOE_LATENT, bits=8, bias=False)
        self.router_biases = nn.Parameter((MOE_EXPERTS,))
        self.moe = ClampedReLU2MoE(
            MOE_LATENT,
            MOE_HIDDEN,
            MOE_EXPERTS,
            MOE_TOPK,
            gated=False,
            bits=4,
            activation_type="relu2",
            normalize_routing_weights=True,
            topk_outside=True,
        )
        self.expert_norm = nn.RMSNorm(MOE_LATENT, eps=NORM_EPS)
        self.up = nn.Linear(MOE_LATENT, DIM, bits=8, bias=False)

    def forward(self, x: Tensor) -> Tensor:
        gd = self.gate_down(x)
        scores = lut_sigmoid(Slice(2, 0, MOE_EXPERTS)(gd))
        latent = Slice(2, MOE_EXPERTS, MOE_EXPERTS + MOE_LATENT)(gd)
        keys = add(scores, reshape(self.router_biases.value(), (1, 1, MOE_EXPERTS)))
        _, topk_ids = TopK(MOE_TOPK)(keys)
        routed = mul(self.moe(latent, scores, selected_experts=topk_ids), MOE_ROUTED_SCALE)
        return self.up(self.expert_norm(routed))


class FusedGDPBlock(nn.Model):
    """Fused GDP block (ffn_type in {'none', 'dense', 'moe'}) over 3 separate (1, T, 3072) streams."""

    def __init__(self, seq: int, ffn_type: str):
        self.seq = seq
        self.ffn_type = ffn_type
        self.attn_read = WideReadV3()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.gdp = FusedGDPSublayerV3(seq, bits=4)
        self.attn_write = WideWriteV3()
        if ffn_type == "dense":
            self.ffn_read = WideReadV3()
            self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
            self.ffn = DenseFFNSublayer(HIDDEN_DIM, bits=4)
            self.ffn_write = WideWriteV3()
        elif ffn_type == "moe":
            self.shortcut_read = WideReadV3()
            self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
            self.routed = FusedRoutedMoE()
            self.ffn_read = WideReadV3()
            self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
            self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)
            self.ffn_write = WideWriteV3()

    def forward(
        self, s0: Tensor, s1: Tensor, s2: Tensor, qkv_hist: Tensor, state: Tensor
    ) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor]:
        routed_out = None
        if self.ffn_type == "moe":
            routed_out = self.routed(self.shortcut_norm(self.shortcut_read(s0, s1, s2)))
        gdp_out, hist_out, st_out, snaps = self.gdp(self.attn_norm(self.attn_read(s0, s1, s2)), qkv_hist, state)
        s0, s1, s2 = self.attn_write(s0, s1, s2, gdp_out)
        if self.ffn_type == "dense":
            s0, s1, s2 = self.ffn_write(s0, s1, s2, self.ffn(self.ffn_norm(self.ffn_read(s0, s1, s2))))
        elif self.ffn_type == "moe":
            shared_out = self.shared(self.ffn_norm(self.ffn_read(s0, s1, s2)))
            s0, s1, s2 = self.ffn_write(s0, s1, s2, add(routed_out, shared_out))
        return s0, s1, s2, hist_out, (snaps if self.seq > 1 else st_out)


class FusedDSAFlashMoEBlock(nn.Model):
    """On-NPU KVCache(2048) + FlashAttention DSA (W8A8) + 512-expert MoE + Shared (pos <= 2048)."""

    def __init__(self, seq: int):
        self.seq = seq
        self.attn_read = WideReadV3()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.cache = nn.KVCache(axis=2, need_align=True, write_back=True)
        self.attention = FlashAttention(
            num_heads=N_HEADS, num_kv_heads=1, is_causal=True,
            q_bits=8, k_bits=8, v_bits=8, p_bits=8,
        )
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteV3()
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.shortcut_read = WideReadV3()
        self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.routed = FusedRoutedMoE()
        self.ffn_read = WideReadV3()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)
        self.ffn_write = WideWriteV3()

    def forward(
        self, s0: Tensor, s1: Tensor, s2: Tensor, valid: Tensor, current: Tensor, ports: CachePorts[Tensor]
    ) -> tuple[Tensor, Tensor, Tensor, Tensor]:
        routed_out = self.routed(self.shortcut_norm(self.shortcut_read(s0, s1, s2)))
        x = self.attn_norm(self.attn_read(s0, s1, s2))
        qkv = self.wqkv(x)
        q_raw = Slice(2, 0, N_HEADS * HEAD_DIM)(qkv)
        k_raw = Slice(2, N_HEADS * HEAD_DIM, (N_HEADS + 1) * HEAD_DIM)(qkv)
        v_raw = Slice(2, (N_HEADS + 1) * HEAD_DIM, DSA_QKV_WIDTH)(qkv)
        q = transpose(reshape(q_raw, (1, self.seq, N_HEADS, HEAD_DIM)), (0, 2, 1, 3))
        k = transpose(reshape(k_raw, (1, self.seq, 1, HEAD_DIM)), (0, 2, 1, 3))
        v = transpose(reshape(v_raw, (1, self.seq, 1, HEAD_DIM)), (0, 2, 1, 3))
        k_full = self.cache(k, ports.key, valid_length=valid, current_length=current)
        v_full = self.cache(v, ports.value, valid_length=valid, current_length=current)
        ctx = self.attention(q, k_full, v_full, past_seq_length=valid, current_input_length=current)
        attn_out = self.wo(reshape(transpose(ctx, (0, 2, 1, 3)), (1, self.seq, N_HEADS * HEAD_DIM)))
        s0, s1, s2 = self.attn_write(s0, s1, s2, attn_out)
        shared_out = self.shared(self.ffn_norm(self.ffn_read(s0, s1, s2)))
        s0, s1, s2 = self.ffn_write(s0, s1, s2, add(routed_out, shared_out))
        k_idx = self.idx_k_norm(self.idx_wk(x))
        return s0, s1, s2, concat((k_raw, v_raw, k_idx), dim=2)


class FusedDSASparsePreBlock(nn.Model):
    """1M-context sparse DSA Part A (shares exact weights with FusedDSAFlashMoEBlock)."""

    def __init__(self, seq: int = 1):
        self.seq = seq
        self.attn_read = WideReadV3()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.idx_q_norm = nn.LayerNorm(DIM, eps=DSA_IDX_EPS)
        self.idx_wq_b = nn.Linear(DIM, DSA_IDX_HEADS * DSA_IDX_DIM, bits=8, bias=False)
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.idx_weights = nn.Linear(DIM, DSA_IDX_HEADS, bits=8, bias=False)
        self.shortcut_read = WideReadV3()
        self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.routed = FusedRoutedMoE()

    def forward(self, s0: Tensor, s1: Tensor, s2: Tensor) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor]:
        routed_out = self.routed(self.shortcut_norm(self.shortcut_read(s0, s1, s2)))
        x = self.attn_norm(self.attn_read(s0, s1, s2))
        qkv = self.wqkv(x)
        q = Slice(2, 0, N_HEADS * HEAD_DIM)(qkv)
        k = Slice(2, N_HEADS * HEAD_DIM, (N_HEADS + 1) * HEAD_DIM)(qkv)
        v = Slice(2, (N_HEADS + 1) * HEAD_DIM, DSA_QKV_WIDTH)(qkv)
        k_idx = self.idx_k_norm(self.idx_wk(x))
        return routed_out, q, concat((k, v, k_idx), dim=2), self.idx_wq_b(self.idx_q_norm(x)), mul(self.idx_weights(x), DSA_IDX_WEIGHT_SCALE)


class FusedDSASparsePostBlock(nn.Model):
    """1M-context sparse DSA Part B over top-2048 selected KV rows (shares weights with Flash block)."""

    def __init__(self, seq: int = 1):
        self.seq = seq
        self.qk = GroupMatMul(N_HEADS)
        self.pv = GroupMatMul(N_HEADS)
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteV3()
        self.ffn_read = WideReadV3()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)
        self.ffn_write = WideWriteV3()

    def forward(
        self, s0: Tensor, s1: Tensor, s2: Tensor, routed_out: Tensor, q: Tensor, ks: Tensor, vs: Tensor, mask: Tensor
    ) -> tuple[Tensor, Tensor, Tensor]:
        qh = transpose(reshape(q, (1, self.seq, N_HEADS, HEAD_DIM)), (0, 2, 1, 3))
        probs = softmax(add(mul(self.qk(qh, transpose(ks, (0, 1, 3, 2))), HEAD_DIM**-0.5), mask), dim=-1)
        ctx = transpose(self.pv(probs, vs), (0, 2, 1, 3))
        s0, s1, s2 = self.attn_write(s0, s1, s2, self.wo(reshape(ctx, (1, self.seq, N_HEADS * HEAD_DIM))))
        shared_out = self.shared(self.ffn_norm(self.ffn_read(s0, s1, s2)))
        return self.ffn_write(s0, s1, s2, add(routed_out, shared_out))


# --- Tail CPU-overlapped Shortcut-MoE stages (blocks 36 & 37 + 38, 39 + HeadSplit2) ---

class CPUMoERouterStub(nn.Model):
    """Computes shortcut_read -> shortcut_norm -> gate_down -> (scores [512], latent [768]) for CPU MXFP4 MoE."""

    def __init__(self):
        self.shortcut_read = WideReadV3()
        self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.gate_down = nn.Linear(DIM, MOE_EXPERTS + MOE_LATENT, bits=8, bias=False)

    def forward(self, s0: Tensor, s1: Tensor, s2: Tensor) -> tuple[Tensor, Tensor]:
        gd = self.gate_down(self.shortcut_norm(self.shortcut_read(s0, s1, s2)))
        return lut_sigmoid(Slice(2, 0, MOE_EXPERTS)(gd)), Slice(2, MOE_EXPERTS, MOE_EXPERTS + MOE_LATENT)(gd)


class B36FlashBodyModel(nn.Model):
    """Block 36 DSA (on-NPU FlashAttention) + shared expert (runs on NPU || CPU b36 MXFP4 MoE)."""

    def __init__(self, seq: int):
        self.seq = seq
        self.attn_read = WideReadV3()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.cache = nn.KVCache(axis=2, need_align=True, write_back=True)
        self.attention = FlashAttention(
            num_heads=N_HEADS, num_kv_heads=1, is_causal=True,
            q_bits=8, k_bits=8, v_bits=8, p_bits=8,
        )
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteV3()
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.ffn_read = WideReadV3()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)

    def forward(
        self, s0: Tensor, s1: Tensor, s2: Tensor, valid: Tensor, current: Tensor, ports: CachePorts[Tensor]
    ) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor]:
        x = self.attn_norm(self.attn_read(s0, s1, s2))
        qkv = self.wqkv(x)
        q_raw = Slice(2, 0, N_HEADS * HEAD_DIM)(qkv)
        k_raw = Slice(2, N_HEADS * HEAD_DIM, (N_HEADS + 1) * HEAD_DIM)(qkv)
        v_raw = Slice(2, (N_HEADS + 1) * HEAD_DIM, DSA_QKV_WIDTH)(qkv)
        q = transpose(reshape(q_raw, (1, self.seq, N_HEADS, HEAD_DIM)), (0, 2, 1, 3))
        k = transpose(reshape(k_raw, (1, self.seq, 1, HEAD_DIM)), (0, 2, 1, 3))
        v = transpose(reshape(v_raw, (1, self.seq, 1, HEAD_DIM)), (0, 2, 1, 3))
        k_full = self.cache(k, ports.key, valid_length=valid, current_length=current)
        v_full = self.cache(v, ports.value, valid_length=valid, current_length=current)
        ctx = self.attention(q, k_full, v_full, past_seq_length=valid, current_input_length=current)
        s0, s1, s2 = self.attn_write(s0, s1, s2, self.wo(reshape(transpose(ctx, (0, 2, 1, 3)), (1, self.seq, N_HEADS * HEAD_DIM))))
        shared_out = self.shared(self.ffn_norm(self.ffn_read(s0, s1, s2)))
        k_idx = self.idx_k_norm(self.idx_wk(x))
        return s0, s1, s2, shared_out, concat((k_raw, v_raw, k_idx), dim=2)


class B36SparsePreModel(nn.Model):
    def __init__(self):
        self.attn_read = WideReadV3()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.idx_q_norm = nn.LayerNorm(DIM, eps=DSA_IDX_EPS)
        self.idx_wq_b = nn.Linear(DIM, DSA_IDX_HEADS * DSA_IDX_DIM, bits=8, bias=False)
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.idx_weights = nn.Linear(DIM, DSA_IDX_HEADS, bits=8, bias=False)

    def forward(self, s0: Tensor, s1: Tensor, s2: Tensor) -> tuple[Tensor, Tensor, Tensor, Tensor]:
        x = self.attn_norm(self.attn_read(s0, s1, s2))
        qkv = self.wqkv(x)
        q = Slice(2, 0, N_HEADS * HEAD_DIM)(qkv)
        k = Slice(2, N_HEADS * HEAD_DIM, (N_HEADS + 1) * HEAD_DIM)(qkv)
        v = Slice(2, (N_HEADS + 1) * HEAD_DIM, DSA_QKV_WIDTH)(qkv)
        k_idx = self.idx_k_norm(self.idx_wk(x))
        return q, concat((k, v, k_idx), dim=2), self.idx_wq_b(self.idx_q_norm(x)), mul(self.idx_weights(x), DSA_IDX_WEIGHT_SCALE)


class B36SparsePostModel(nn.Model):
    def __init__(self):
        self.qk = GroupMatMul(N_HEADS)
        self.pv = GroupMatMul(N_HEADS)
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteV3()
        self.ffn_read = WideReadV3()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)

    def forward(
        self, s0: Tensor, s1: Tensor, s2: Tensor, q: Tensor, ks: Tensor, vs: Tensor, mask: Tensor
    ) -> tuple[Tensor, Tensor, Tensor, Tensor]:
        qh = transpose(reshape(q, (1, 1, N_HEADS, HEAD_DIM)), (0, 2, 1, 3))
        probs = softmax(add(mul(self.qk(qh, transpose(ks, (0, 1, 3, 2))), HEAD_DIM**-0.5), mask), dim=-1)
        ctx = transpose(self.pv(probs, vs), (0, 2, 1, 3))
        s0, s1, s2 = self.attn_write(s0, s1, s2, self.wo(reshape(ctx, (1, 1, N_HEADS * HEAD_DIM))))
        return s0, s1, s2, self.shared(self.ffn_norm(self.ffn_read(s0, s1, s2)))


class CPUMoEFinishStage(nn.Model):
    def __init__(self):
        self.expert_norm = nn.RMSNorm(MOE_LATENT, eps=NORM_EPS)
        self.up = nn.Linear(MOE_LATENT, DIM, bits=8, bias=False)
        self.ffn_write = WideWriteV3()

    def forward(
        self, s0: Tensor, s1: Tensor, s2: Tensor, shared_out: Tensor, routed_latent: Tensor
    ) -> tuple[Tensor, Tensor, Tensor]:
        routed_out = self.up(self.expert_norm(routed_latent))
        return self.ffn_write(s0, s1, s2, add(routed_out, shared_out))


class B37BodyModel(nn.Model):
    """Block 37 GDP + shared expert (runs on NPU || CPU b37 MXFP4 MoE)."""

    def __init__(self, seq: int):
        self.seq = seq
        self.attn_read = WideReadV3()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.gdp = FusedGDPSublayerV3(seq, bits=4)
        self.attn_write = WideWriteV3()
        self.ffn_read = WideReadV3()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)

    def forward(
        self, s0: Tensor, s1: Tensor, s2: Tensor, qkv_hist: Tensor, state: Tensor
    ) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor, Tensor]:
        gdp_out, hist_out, st_out, snaps = self.gdp(self.attn_norm(self.attn_read(s0, s1, s2)), qkv_hist, state)
        s0, s1, s2 = self.attn_write(s0, s1, s2, gdp_out)
        shared_out = self.shared(self.ffn_norm(self.ffn_read(s0, s1, s2)))
        return s0, s1, s2, shared_out, hist_out, (snaps if self.seq > 1 else st_out)


class TapReadoutStage(nn.Model):
    def __init__(self):
        self.readout = WideReadV3()

    def forward(self, s0: Tensor, s1: Tensor, s2: Tensor) -> Tensor:
        return self.readout(s0, s1, s2)


class ReadoutHeadSplit2(nn.Model):
    """2-way split W4 lm_head (h0: 0..131072, h1: 131072..262144) achieving 101.5 GB/s on XH2A."""

    def __init__(self, bits: int = 4):
        self.readout = WideReadV3()
        self.norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.h0 = nn.Linear(DIM, HALF_VOCAB, bits=bits, bias=False)
        self.h1 = nn.Linear(DIM, HALF_VOCAB, bits=bits, bias=False)

    def forward(self, s0: Tensor, s1: Tensor, s2: Tensor) -> tuple[Tensor, Tensor, Tensor]:
        tap = self.readout(s0, s1, s2)
        h = self.norm(tap)
        logits = concat((self.h0(h), self.h1(h)), dim=-1)
        return argmax(logits, dim=-1), h, tap


class DraftHead128kModel(nn.Model):
    """Zero-extra-DDR 128K draft head sharing HeadSplit2.h0 (outputs raw FP16 logits for NEON Viterbi)."""

    def __init__(self, bits: int = 4):
        self.h0 = nn.Linear(DIM, HALF_VOCAB, bits=bits, bias=False)

    def forward(self, hidden: Tensor) -> Tensor:
        return self.h0(hidden)


class DraftHeadFullModel(nn.Model):
    """Full-vocab argmax draft head sharing h0+h1 (0 extra DDR; used by optional --mtp)."""

    def __init__(self, bits: int = 4):
        self.h0 = nn.Linear(DIM, HALF_VOCAB, bits=bits, bias=False)
        self.h1 = nn.Linear(DIM, HALF_VOCAB, bits=bits, bias=False)

    def forward(self, hidden: Tensor) -> Tensor:
        return argmax(concat((self.h0(hidden), self.h1(hidden)), dim=-1), dim=-1)


# --- DFlash2 (TensorFold/NemoChonk-Nano-95B-A7B-DFlash2) ---

class DFlash2FCModel(nn.Model):
    def __init__(self, seq: int):
        del seq
        self.fc = nn.Linear(5 * DIM, DIM, bits=8, bias=False)
        self.hidden_norm = nn.RMSNorm(DIM, eps=DFLASH_EPS)

    def forward(self, taps: Tensor) -> Tensor:
        return self.hidden_norm(self.fc(taps))


class DFlash2Conv4(nn.Module):
    def __init__(self):
        self.g = DIM // DFLASH_CONV_GROUP
        self.base_kernel = nn.Parameter((2, DFLASH_CONV_K, DIM))
        self.kernel_projection = nn.Linear(DIM, 2 * DFLASH_CONV_K * self.g, bits=8, bias=False)

    def apply_taps(self, x: Tensor, p: Tensor, side: int) -> Tensor:
        base = reshape(self.base_kernel.value(), (1, 2 * DFLASH_CONV_K, DIM))

        def w_tap(k_idx: int) -> Tensor:
            ix = side * DFLASH_CONV_K + k_idx
            fixed = reshape(Slice(1, ix, ix + 1)(base), (1, 1, self.g, DFLASH_CONV_GROUP))
            delta = reshape(Slice(2, ix * self.g, (ix + 1) * self.g)(p), (1, DFLASH_BLOCK, self.g, 1))
            return reshape(add(fixed, delta), (1, DFLASH_BLOCK, DIM))

        out = mul(x, w_tap(0))
        for lag in range(1, DFLASH_CONV_K):
            w = w_tap(lag)
            prev = Slice(1, 0, DFLASH_BLOCK - lag)(x)
            w_tail = Slice(1, lag, DFLASH_BLOCK)(w)
            zero_head = mul(Slice(1, 0, lag)(x), 0.0)
            out = add(out, concat((zero_head, mul(prev, w_tail)), dim=1))
        return out


class DFlash2Layer(nn.Module):
    def __init__(self, use_rope: bool):
        self.input_layernorm = nn.RMSNorm(DIM, eps=DFLASH_EPS)
        self.attention_conv = DFlash2Conv4()
        self.q_proj = nn.Linear(DIM, DFLASH_HEADS * DFLASH_HEAD_DIM, bits=4, bias=False)
        self.k_proj = nn.Linear(DIM, DFLASH_KV_HEADS * DFLASH_HEAD_DIM, bits=4, bias=False)
        self.v_proj = nn.Linear(DIM, DFLASH_KV_HEADS * DFLASH_HEAD_DIM, bits=4, bias=False)
        self.o_proj = nn.Linear(DFLASH_HEADS * DFLASH_HEAD_DIM, DIM, bits=4, bias=False)
        self.q_norm = nn.RMSNorm(DFLASH_HEAD_DIM, eps=DFLASH_EPS)
        self.k_norm = nn.RMSNorm(DFLASH_HEAD_DIM, eps=DFLASH_EPS)
        self.rope = RoPE() if use_rope else None
        self.qk = GroupMatMul(DFLASH_HEADS // DFLASH_KV_HEADS)
        self.pv = GroupMatMul(DFLASH_HEADS // DFLASH_KV_HEADS)
        self.post_attention_layernorm = nn.RMSNorm(DIM, eps=DFLASH_EPS)
        self.mlp_conv = DFlash2Conv4()
        self.gate_proj = nn.Linear(DIM, DFLASH_INTERMEDIATE, bits=4, bias=False)
        self.up_proj = nn.Linear(DIM, DFLASH_INTERMEDIATE, bits=4, bias=False)
        self.down_proj = nn.Linear(DFLASH_INTERMEDIATE, DIM, bits=4, bias=False)

    def forward(self, x: Tensor, context: Tensor, cos: Tensor, sin: Tensor, mask: Tensor) -> Tensor:
        y = self.input_layernorm(x)
        pa = self.attention_conv.kernel_projection(y)
        yc = self.attention_conv.apply_taps(y, pa, 0)
        inputs = concat((context, yc), dim=1)
        q = transpose(self.q_norm(reshape(self.q_proj(yc), (1, DFLASH_BLOCK, DFLASH_HEADS, DFLASH_HEAD_DIM))), (0, 2, 1, 3))
        k = transpose(self.k_norm(reshape(self.k_proj(inputs), (1, DFLASH_TOTAL, DFLASH_KV_HEADS, DFLASH_HEAD_DIM))), (0, 2, 1, 3))
        v = transpose(reshape(self.v_proj(inputs), (1, DFLASH_TOTAL, DFLASH_KV_HEADS, DFLASH_HEAD_DIM)), (0, 2, 1, 3))
        if self.rope is not None:
            q = self.rope(q, Slice(2, DFLASH_CONTEXT, DFLASH_TOTAL)(cos), Slice(2, DFLASH_CONTEXT, DFLASH_TOTAL)(sin))
            k = self.rope(k, cos, sin)
        probs = softmax(add(mul(self.qk(q, transpose(k, (0, 1, 3, 2))), DFLASH_HEAD_DIM**-0.5), mask), dim=-1)
        attn_out = self.o_proj(reshape(transpose(self.pv(probs, v), (0, 2, 1, 3)), (1, DFLASH_BLOCK, DIM)))
        x = add(x, self.attention_conv.apply_taps(attn_out, pa, 1))
        ym = self.post_attention_layernorm(x)
        pm = self.mlp_conv.kernel_projection(ym)
        ymc = self.mlp_conv.apply_taps(ym, pm, 0)
        mlp_out = self.down_proj(mul(lut_silu(self.gate_proj(ymc)), self.up_proj(ymc)))
        return add(x, self.mlp_conv.apply_taps(mlp_out, pm, 1))


class DFlash2BodyModel(nn.Model):
    """DFlash2 5-layer drafter returning (hidden [1, 6, 3072], selector gate [1, 6, 256])."""

    def __init__(self):
        self.layers = nn.ModuleList([DFlash2Layer(use_rope=(i not in DFLASH_NO_ROPE_LAYERS)) for i in range(DFLASH_LAYERS)])
        self.norm = nn.RMSNorm(DIM, eps=DFLASH_EPS)
        self.hidden_projection = nn.Linear(DIM, DFLASH_SELECTOR_RANK, bits=8, bias=False)

    def forward(
        self, x: Tensor, context: Tensor, cos: Tensor, sin: Tensor, mask: Tensor
    ) -> tuple[Tensor, Tensor]:
        for layer in self.layers:
            x = layer(x, context, cos, sin, mask)
        h = self.norm(Slice(1, 1, 1 + DRAFT_LEN)(x))
        return h, self.hidden_projection(h)


# --- Optional Native MTP Drafter (mtp_layers.0) ---

class MTPPreModel(nn.Model):
    def __init__(self):
        self.norm_e = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.norm_h = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.eh_proj = nn.Linear(2 * DIM, DIM, bits=8, bias=False)
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.idx_q_norm = nn.LayerNorm(DIM, eps=DSA_IDX_EPS)
        self.idx_wq_b = nn.Linear(DIM, DSA_IDX_HEADS * DSA_IDX_DIM, bits=8, bias=False)
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.idx_weights = nn.Linear(DIM, DSA_IDX_HEADS, bits=8, bias=False)
        self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.routed = FusedRoutedMoE()

    def forward(self, embed: Tensor, hidden: Tensor) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor, Tensor]:
        res = self.eh_proj(concat((self.norm_e(embed), self.norm_h(hidden)), dim=-1))
        routed_out = self.routed(self.shortcut_norm(res))
        x = self.attn_norm(res)
        qkv = self.wqkv(x)
        q = Slice(2, 0, N_HEADS * HEAD_DIM)(qkv)
        k = Slice(2, N_HEADS * HEAD_DIM, (N_HEADS + 1) * HEAD_DIM)(qkv)
        v = Slice(2, (N_HEADS + 1) * HEAD_DIM, DSA_QKV_WIDTH)(qkv)
        kv_kidx = concat((k, v, self.idx_k_norm(self.idx_wk(x))), dim=2)
        return res, routed_out, q, kv_kidx, self.idx_wq_b(self.idx_q_norm(x)), mul(self.idx_weights(x), DSA_IDX_WEIGHT_SCALE)


class MTPPostModel(nn.Model):
    def __init__(self):
        self.qk = GroupMatMul(N_HEADS)
        self.pv = GroupMatMul(N_HEADS)
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)
        self.mtp_norm = nn.RMSNorm(DIM, eps=NORM_EPS)

    def forward(
        self, res: Tensor, routed_out: Tensor, q: Tensor, ks: Tensor, vs: Tensor, mask: Tensor
    ) -> tuple[Tensor, Tensor]:
        qh = transpose(reshape(q, (1, 1, N_HEADS, HEAD_DIM)), (0, 2, 1, 3))
        probs = softmax(add(mul(self.qk(qh, transpose(ks, (0, 1, 3, 2))), HEAD_DIM**-0.5), mask), dim=-1)
        ctx = transpose(self.pv(probs, vs), (0, 2, 1, 3))
        res = add(res, self.wo(reshape(ctx, (1, 1, N_HEADS * HEAD_DIM))))
        out_res = add(res, add(routed_out, self.shared(self.ffn_norm(res))))
        return self.mtp_norm(out_res), out_res


# --- Checkpoint extraction helpers ---

class ShardReader:
    def __init__(self, source: Path):
        self.source = source
        self.weight_map: dict[str, str] = json.loads(
            (source / "consolidated.safetensors.index.json").read_text()
        )["weight_map"]

    def read_many(self, keys: list[str]) -> dict[str, torch.Tensor]:
        by_shard: dict[str, list[str]] = {}
        for k in keys:
            by_shard.setdefault(self.weight_map[k], []).append(k)
        out: dict[str, torch.Tensor] = {}
        for shard, skeys in by_shard.items():
            with safe_open(self.source / shard, framework="pt") as f:
                for k in skeys:
                    out[k] = f.get_tensor(k)
        return out

    def stack_mxfp4_experts(self, prefix: str) -> tuple[torch.Tensor, torch.Tensor]:
        w1 = torch.empty((MOE_EXPERTS, MOE_HIDDEN, MOE_LATENT), dtype=torch.float16)
        w2 = torch.empty((MOE_EXPERTS, MOE_LATENT, MOE_HIDDEN), dtype=torch.float16)
        keys = []
        for e in range(MOE_EXPERTS):
            keys.extend([
                f"{prefix}.experts.{e}.w1.weight",
                f"{prefix}.experts.{e}.w1.weight_scale",
                f"{prefix}.experts.{e}.w2.weight",
                f"{prefix}.experts.{e}.w2.weight_scale",
            ])
        raw = self.read_many(keys)

        def unpack_one(e: int):
            w1[e] = unpack_mxfp4(raw[f"{prefix}.experts.{e}.w1.weight"], raw[f"{prefix}.experts.{e}.w1.weight_scale"])
            w2[e] = unpack_mxfp4(raw[f"{prefix}.experts.{e}.w2.weight"], raw[f"{prefix}.experts.{e}.w2.weight_scale"])

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(unpack_one, range(MOE_EXPERTS)))
        return w1, w2

    def stack_raw_mxfp4_experts(self, prefix: str) -> dict[str, torch.Tensor]:
        keys = []
        for e in range(MOE_EXPERTS):
            keys.extend([
                f"{prefix}.experts.{e}.w1.weight",
                f"{prefix}.experts.{e}.w1.weight_scale",
                f"{prefix}.experts.{e}.w2.weight",
                f"{prefix}.experts.{e}.w2.weight_scale",
            ])
        raw = self.read_many(keys)
        return {
            "w1_q": torch.stack([raw[f"{prefix}.experts.{e}.w1.weight"] for e in range(MOE_EXPERTS)], dim=0).contiguous(),
            "w1_s": torch.stack([raw[f"{prefix}.experts.{e}.w1.weight_scale"] for e in range(MOE_EXPERTS)], dim=0).contiguous(),
            "w2_q": torch.stack([raw[f"{prefix}.experts.{e}.w2.weight"] for e in range(MOE_EXPERTS)], dim=0).contiguous(),
            "w2_s": torch.stack([raw[f"{prefix}.experts.{e}.w2.weight_scale"] for e in range(MOE_EXPERTS)], dim=0).contiguous(),
        }


def extract_fused_block_tensors(
    reader: ShardReader, spec: BlockSpec, prefix: str, *, include_npu_moe: bool = True
) -> dict[str, torch.Tensor]:
    p = f"layers.{spec.mixer_sublayer}"
    need = [
        f"{p}.attention_connection.reader.read_logit",
        f"{p}.attention_connection.writer.write_logit",
        f"{p}.attention_connection.writer.discount.retention_logit",
        f"{p}.attention_norm.weight",
        f"{p}.attention.wq.weight",
        f"{p}.attention.wk.weight",
        f"{p}.attention.wv.weight",
        f"{p}.attention.wo.weight",
    ]
    if spec.mixer_type == "gdp":
        need.extend([
            f"{p}.attention.wo_gate.weight",
            f"{p}.attention.w_decay.weight",
            f"{p}.attention.w_beta.weight",
            f"{p}.attention.q_conv1d.weight",
            f"{p}.attention.k_conv1d.weight",
            f"{p}.attention.v_conv1d.weight",
            f"{p}.attention.decay.A_log",
            f"{p}.attention.decay.dt_bias",
            f"{p}.attention.o_norm.weight",
        ])
    else:
        need.extend([
            f"{p}.attention.indexer.q_input_norm.weight",
            f"{p}.attention.indexer.q_input_norm.bias",
            f"{p}.attention.indexer.wq_b.weight",
            f"{p}.attention.indexer.wk.weight",
            f"{p}.attention.indexer.k_norm.weight",
            f"{p}.attention.indexer.k_norm.bias",
            f"{p}.attention.indexer.weights_proj.weight",
        ])

    if spec.ffn_type == "dense":
        fp = f"layers.{spec.ffn_sublayer}"
        need.extend([
            f"{fp}.ffn_connection.reader.read_logit",
            f"{fp}.ffn_connection.writer.write_logit",
            f"{fp}.ffn_connection.writer.discount.retention_logit",
            f"{fp}.ffn_norm.weight",
            f"{fp}.ffn.ffn.w1.weight",
            f"{fp}.ffn.ffn.w2.weight",
        ])
    elif spec.ffn_type == "moe":
        need.extend([
            f"{p}.shortcut_moe_reader.read_logit",
            f"{p}.shortcut_moe_pre_norm.weight",
            f"{p}.gate.weight",
            f"{p}.router_biases",
            f"{p}.routed_expert_down_proj.weight",
            f"{p}.routed_expert_norm.weight",
            f"{p}.routed_expert_up_proj.weight",
            f"{p}.ffn_connection.reader.read_logit",
            f"{p}.ffn_connection.writer.write_logit",
            f"{p}.ffn_connection.writer.discount.retention_logit",
            f"{p}.ffn_norm.weight",
            f"{p}.shared_experts.w1.weight",
            f"{p}.shared_experts.w2.weight",
        ])

    raw = reader.read_many(need)
    f16 = lambda k: raw[k].to(torch.float16).contiguous()
    out: dict[str, torch.Tensor] = {}

    _put_read(out, f"{prefix}.attn_read", raw[f"{p}.attention_connection.reader.read_logit"])
    _put_write(
        out,
        f"{prefix}.attn_write",
        raw[f"{p}.attention_connection.writer.write_logit"],
        raw[f"{p}.attention_connection.writer.discount.retention_logit"],
    )
    out[f"{prefix}.attn_norm.weight"] = f16(f"{p}.attention_norm.weight")

    if spec.mixer_type == "gdp":
        pad_rows = torch.zeros((DECAY_BETA_PAD - DECAY_BETA_WIDTH, DIM), dtype=torch.float16)
        out[f"{prefix}.gdp.wqkv_gate_db.weight"] = torch.cat([
            f16(f"{p}.attention.wq.weight"),
            f16(f"{p}.attention.wk.weight"),
            f16(f"{p}.attention.wv.weight"),
            f16(f"{p}.attention.wo_gate.weight"),
            f16(f"{p}.attention.w_decay.weight"),
            f16(f"{p}.attention.w_beta.weight"),
            pad_rows,
        ], dim=0).contiguous()
        out[f"{prefix}.gdp.wo.weight"] = f16(f"{p}.attention.wo.weight")
        # Transpose qkv_conv [16896, 4] -> [4, 16896] for contiguous (1, 3+T, 16896) conv4
        qkv_conv = torch.cat([
            f16(f"{p}.attention.q_conv1d.weight"),
            f16(f"{p}.attention.k_conv1d.weight"),
            f16(f"{p}.attention.v_conv1d.weight"),
        ], dim=0)
        out[f"{prefix}.gdp.qkv_conv"] = qkv_conv.T.contiguous()
        out[f"{prefix}.gdp.neg_A_exp"] = (-torch.exp(raw[f"{p}.attention.decay.A_log"].float())).to(torch.float16).contiguous()
        out[f"{prefix}.gdp.dt_bias"] = f16(f"{p}.attention.decay.dt_bias")
        out[f"{prefix}.gdp.o_norm_unit.weight"] = torch.ones(GDP_V_DIM, dtype=torch.float16)
        out[f"{prefix}.gdp.o_norm_w"] = f16(f"{p}.attention.o_norm.weight").view(1, 1, GDP_HEADS, GDP_V_DIM).contiguous()
    else:
        out[f"{prefix}.wqkv.weight"] = torch.cat([
            f16(f"{p}.attention.wq.weight"),
            f16(f"{p}.attention.wk.weight"),
            f16(f"{p}.attention.wv.weight"),
        ], dim=0).contiguous()
        out[f"{prefix}.wo.weight"] = f16(f"{p}.attention.wo.weight")
        out[f"{prefix}.idx_q_norm.weight"] = f16(f"{p}.attention.indexer.q_input_norm.weight")
        out[f"{prefix}.idx_q_norm.bias"] = f16(f"{p}.attention.indexer.q_input_norm.bias")
        out[f"{prefix}.idx_wq_b.weight"] = f16(f"{p}.attention.indexer.wq_b.weight")
        out[f"{prefix}.idx_wk.weight"] = f16(f"{p}.attention.indexer.wk.weight")
        out[f"{prefix}.idx_k_norm.weight"] = f16(f"{p}.attention.indexer.k_norm.weight")
        out[f"{prefix}.idx_k_norm.bias"] = f16(f"{p}.attention.indexer.k_norm.bias")
        out[f"{prefix}.idx_weights.weight"] = f16(f"{p}.attention.indexer.weights_proj.weight")

    if spec.ffn_type == "dense":
        fp = f"layers.{spec.ffn_sublayer}"
        _put_read(out, f"{prefix}.ffn_read", raw[f"{fp}.ffn_connection.reader.read_logit"])
        _put_write(
            out,
            f"{prefix}.ffn_write",
            raw[f"{fp}.ffn_connection.writer.write_logit"],
            raw[f"{fp}.ffn_connection.writer.discount.retention_logit"],
        )
        out[f"{prefix}.ffn_norm.weight"] = f16(f"{fp}.ffn_norm.weight")
        out[f"{prefix}.ffn.w1.weight"] = f16(f"{fp}.ffn.ffn.w1.weight")
        out[f"{prefix}.ffn.w2.weight"] = f16(f"{fp}.ffn.ffn.w2.weight")
    elif spec.ffn_type == "moe":
        _put_read(out, f"{prefix}.ffn_read", raw[f"{p}.ffn_connection.reader.read_logit"])
        _put_write(
            out,
            f"{prefix}.ffn_write",
            raw[f"{p}.ffn_connection.writer.write_logit"],
            raw[f"{p}.ffn_connection.writer.discount.retention_logit"],
        )
        out[f"{prefix}.ffn_norm.weight"] = f16(f"{p}.ffn_norm.weight")
        out[f"{prefix}.shared.w1.weight"] = f16(f"{p}.shared_experts.w1.weight")
        out[f"{prefix}.shared.w2.weight"] = f16(f"{p}.shared_experts.w2.weight")
        gate_down = torch.cat([f16(f"{p}.gate.weight"), f16(f"{p}.routed_expert_down_proj.weight")], dim=0).contiguous()
        if include_npu_moe:
            _put_read(out, f"{prefix}.shortcut_read", raw[f"{p}.shortcut_moe_reader.read_logit"])
            out[f"{prefix}.shortcut_norm.weight"] = f16(f"{p}.shortcut_moe_pre_norm.weight")
            out[f"{prefix}.routed.gate_down.weight"] = gate_down
            out[f"{prefix}.routed.router_biases"] = f16(f"{p}.router_biases")
            out[f"{prefix}.routed.expert_norm.weight"] = f16(f"{p}.routed_expert_norm.weight")
            out[f"{prefix}.routed.up.weight"] = f16(f"{p}.routed_expert_up_proj.weight")
            w1, w2 = reader.stack_mxfp4_experts(p)
            out[f"{prefix}.routed.moe.up.weight"] = w1
            out[f"{prefix}.routed.moe.down.weight"] = w2
        else:
            _put_read(out, f"{prefix}_route.shortcut_read", raw[f"{p}.shortcut_moe_reader.read_logit"])
            out[f"{prefix}_route.shortcut_norm.weight"] = f16(f"{p}.shortcut_moe_pre_norm.weight")
            out[f"{prefix}_route.gate_down.weight"] = gate_down
            out[f"{prefix}_fin.expert_norm.weight"] = f16(f"{p}.routed_expert_norm.weight")
            out[f"{prefix}_fin.up.weight"] = f16(f"{p}.routed_expert_up_proj.weight")
            _put_write(
                out,
                f"{prefix}_fin.ffn_write",
                raw[f"{p}.ffn_connection.writer.write_logit"],
                raw[f"{p}.ffn_connection.writer.discount.retention_logit"],
            )

    return out


class Mistral5Pipe(CraftExportPipeline):
    def __init__(self, spec_fn, *, model_dir: Path, model_name: str):
        self._spec_fn = spec_fn
        super().__init__(model_dir=model_dir, model_name=model_name)

    def build_graphs(self):
        return self._spec_fn()


def _build_commit_spec(
    component: str,
    weight_group: str,
    name: str,
    bucket: int,
    gdp_block_indices: list[int],
    width: int,
    jobs: int,
) -> CraftGraphSpec:
    """Zero-weight on-device DynamicSlice commit graph for all GDP blocks in one segment."""
    bd = nn.ModelBindings()
    blk = GDPCommitLayer(width).as_block()
    inputs: dict[str, tir.TensorSpec] = {
        "accept_idx": tir.TensorSpec((1,), "int32"),
        "h_start": tir.TensorSpec((1,), "int32"),
    }
    for bi in gdp_block_indices:
        inputs[f"h{bi}"] = tir.TensorSpec((1, 3 + width, QKV_WIDTH))
        inputs[f"s{bi}"] = tir.TensorSpec((1, width, GDP_HEADS, GDP_K_DIM, GDP_V_DIM))
    gb = tir.GraphBuilder(inputs)
    outs: dict[str, tir.TensorHandle] = {}
    acc = gb.input("accept_idx")
    hst = gb.input("h_start")
    for bi in gdp_block_indices:
        ho, so = gb.call(blk, gb.input(f"h{bi}"), gb.input(f"s{bi}"), acc, hst, outputs=2)
        outs[f"h{bi}"] = ho
        outs[f"s{bi}"] = so
    return CraftGraphSpec(
        component=component,
        bucket=bucket,
        name=name,
        weight_group=weight_group,
        program=gb.build(outs),
        registry=bd.finish(),
        compile_options=_llm_opts(len(gdp_block_indices), jobs, opt_level=2, flash_attention=2),
    )


def _build_segment_specs(
    seg_name: str,
    block_indices: list[int],
    all_specs: list[BlockSpec],
    *,
    append_b36_route: bool,
    with_sparse: bool,
    jobs: int,
) -> list[CraftGraphSpec]:
    """Build T=1/T=3/T=7 monolithic Flash graphs + zero-weight commit_w{3,7} + 1M-ctx sparse graphs."""
    specs_out: list[CraftGraphSpec] = []
    seg_blocks = [all_specs[i] for i in block_indices]
    gdp_indices = [s.block_idx for s in seg_blocks if s.mixer_type == "gdp"]

    # 1. Monolithic fast-path graphs (pos <= 2048): T=1 (O3), T=3 (O3 odd), T=7 (O2 odd)
    for seq in (1, *VERIFY_WIDTHS):
        ol = 3 if seq in (1, 3) else 2
        bd = nn.ModelBindings()
        in_specs: dict[str, tir.TensorSpec] = {
            "x0": tir.TensorSpec((1, seq, DIM)),
            "x1": tir.TensorSpec((1, seq, DIM)),
            "x2": tir.TensorSpec((1, seq, DIM)),
            "valid": tir.TensorSpec((1,), "int32"),
            "current": tir.TensorSpec((1,), "int32"),
        }
        for bi in gdp_indices:
            in_specs[f"h{bi}"] = tir.TensorSpec((1, 3, QKV_WIDTH))
            in_specs[f"s{bi}"] = tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM))
        gb = tir.GraphBuilder(in_specs)
        x0, x1, x2 = gb.input("x0"), gb.input("x1"), gb.input("x2")
        valid = gb.input("valid")
        current = gb.input("current")
        outs: dict[str, tir.TensorHandle] = {}

        for s in seg_blocks:
            if s.mixer_type == "gdp":
                st = bd.bind_model(
                    FusedGDPBlock(seq, s.ffn_type),
                    prefix="layers",
                    logical_prefix=f"gdp_{s.ffn_type}_t{seq}",
                    indices=(s.block_idx,),
                )
                x0, x1, x2, ho, so = gb.call(
                    st, x0, x1, x2, gb.input(f"h{s.block_idx}"), gb.input(f"s{s.block_idx}"), outputs=5
                )
                outs[f"h{s.block_idx}"] = ho
                outs[f"s{s.block_idx}"] = so
            else:
                kv_p = kv_cache_ports((1, 1, DSA_TOPK, HEAD_DIM), cache_hmfp=True)
                st = bd.bind_model(
                    FusedDSAFlashMoEBlock(seq),
                    prefix="layers",
                    logical_prefix=f"dsa_flash_moe_t{seq}",
                    indices=(s.block_idx,),
                    layer_ports=kv_p,
                )
                x0, x1, x2, kv_kidx = gb.call(st, x0, x1, x2, valid, current, outputs=4)
                outs[f"kv{s.block_idx}"] = kv_kidx

            if s.block_idx in DFLASH_TAPS:
                tap_st = bd.bind_model(TapReadoutStage(), prefix="tap_ro", logical_prefix=f"tap_ro_t{seq}")
                outs[f"tap_{s.block_idx}"] = gb.call(tap_st, x0, x1, x2, outputs=1)

        if append_b36_route:
            rt_st = bd.bind_model(CPUMoERouterStub(), prefix="layers.36_route", logical_prefix=f"cpu_moe_route_t{seq}")
            sc36, lat36 = gb.call(rt_st, x0, x1, x2, outputs=2)
            outs["scores_36"] = sc36
            outs["latent_36"] = lat36

        outs["x0"], outs["x1"], outs["x2"] = x0, x1, x2
        specs_out.append(
            CraftGraphSpec(
                component=seg_name,
                bucket=seq,
                name=f"{seg_name}_t{seq}",
                weight_group=seg_name,
                program=gb.build(outs),
                registry=bd.finish(),
                compile_options=_llm_opts(len(seg_blocks), jobs, opt_level=ol, flash_attention=2),
            )
        )

    # 2. Per-segment zero-weight on-device GDP commit graphs for T=3 & T=7 (~0.38 ms/seg vs 67.6 ms CPU!)
    for c_idx, w in enumerate(VERIFY_WIDTHS, start=50):
        specs_out.append(
            _build_commit_spec(seg_name, seg_name, f"{seg_name}_commit_w{w}", c_idx, gdp_indices, w, jobs)
        )

    # 3. Shared-weight 1M-context sparse-DSA graphs (pos > 2048, T=1, O3)
    if with_sparse:
        dsa_positions = [i for i, s in enumerate(seg_blocks) if s.mixer_type == "dsa"]
        sub_idx = 0
        bucket_id = 100
        prev_dsa: BlockSpec | None = None
        cursor = 0
        for dpos in dsa_positions + [len(seg_blocks)]:
            is_last = dpos == len(seg_blocks)
            mid_gdps = seg_blocks[cursor:dpos]
            end_dsa = None if is_last else seg_blocks[dpos]

            bd = nn.ModelBindings()
            in_specs = {
                "x0": tir.TensorSpec((1, 1, DIM)),
                "x1": tir.TensorSpec((1, 1, DIM)),
                "x2": tir.TensorSpec((1, 1, DIM)),
            }
            if prev_dsa is not None:
                in_specs["routed_out"] = tir.TensorSpec((1, 1, DIM))
                in_specs["q"] = tir.TensorSpec((1, 1, N_HEADS * HEAD_DIM))
                in_specs["ks"] = tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM))
                in_specs["vs"] = tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM))
                in_specs["mask"] = tir.TensorSpec((1, 1, 1, DSA_TOPK))
            for g in mid_gdps:
                in_specs[f"h{g.block_idx}"] = tir.TensorSpec((1, 3, QKV_WIDTH))
                in_specs[f"s{g.block_idx}"] = tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM))

            gb = tir.GraphBuilder(in_specs)
            x0, x1, x2 = gb.input("x0"), gb.input("x1"), gb.input("x2")
            outs = {}
            if prev_dsa is not None:
                post_st = bd.bind_model(
                    FusedDSASparsePostBlock(1),
                    prefix="layers",
                    logical_prefix="dsa_sp_post_t1",
                    indices=(prev_dsa.block_idx,),
                )
                x0, x1, x2 = gb.call(
                    post_st, x0, x1, x2, gb.input("routed_out"), gb.input("q"),
                    gb.input("ks"), gb.input("vs"), gb.input("mask"), outputs=3,
                )
            for g in mid_gdps:
                gst = bd.bind_model(
                    FusedGDPBlock(1, g.ffn_type),
                    prefix="layers",
                    logical_prefix=f"gdp_{g.ffn_type}_t1",
                    indices=(g.block_idx,),
                )
                x0, x1, x2, ho, so = gb.call(gst, x0, x1, x2, gb.input(f"h{g.block_idx}"), gb.input(f"s{g.block_idx}"), outputs=5)
                outs[f"h{g.block_idx}"] = ho
                outs[f"s{g.block_idx}"] = so
                if g.block_idx in DFLASH_TAPS:
                    tap_st = bd.bind_model(TapReadoutStage(), prefix="tap_ro", logical_prefix="tap_ro_t1")
                    outs[f"tap_{g.block_idx}"] = gb.call(tap_st, x0, x1, x2, outputs=1)

            if end_dsa is not None:
                pre_st = bd.bind_model(
                    FusedDSASparsePreBlock(1),
                    prefix="layers",
                    logical_prefix="dsa_sp_pre_t1",
                    indices=(end_dsa.block_idx,),
                )
                r_out, q_out, kvk, qi, wi = gb.call(pre_st, x0, x1, x2, outputs=5)
                outs["routed_out"] = r_out
                outs["q"] = q_out
                outs["kv_kidx"] = kvk
                outs["q_idx"] = qi
                outs["w_idx"] = wi
            elif append_b36_route:
                rt_st = bd.bind_model(CPUMoERouterStub(), prefix="layers.36_route", logical_prefix="cpu_moe_route_t1")
                sc36, lat36 = gb.call(rt_st, x0, x1, x2, outputs=2)
                outs["scores_36"] = sc36
                outs["latent_36"] = lat36

            outs["x0"], outs["x1"], outs["x2"] = x0, x1, x2
            specs_out.append(
                CraftGraphSpec(
                    component=seg_name,
                    bucket=bucket_id,
                    name=f"{seg_name}_sp{sub_idx}_t1",
                    weight_group=seg_name,
                    program=gb.build(outs),
                    registry=bd.finish(),
                    compile_options=_llm_opts(20, jobs, opt_level=3, flash_attention=2),
                )
            )
            sub_idx += 1
            bucket_id += 1
            prev_dsa = end_dsa
            cursor = dpos + 1

    return specs_out


def _build_tail_specs(head_bits: int, *, with_sparse: bool, jobs: int) -> list[CraftGraphSpec]:
    """Build seg_tail graphs: b36/b37/tail_head for T={1,3,7}, tail_commit_w{3,7}, draft_head_128k_t6, draft_head_t1."""
    specs: list[CraftGraphSpec] = []
    bucket = 1

    for seq in (1, *VERIFY_WIDTHS):
        ol = 3 if seq in (1, 3) else 2
        # 1. b36_body
        bd = nn.ModelBindings()
        kv_p = kv_cache_ports((1, 1, DSA_TOPK, HEAD_DIM), cache_hmfp=True)
        m36 = bd.bind_model(B36FlashBodyModel(seq), prefix="layers.36", layer_ports=kv_p)
        gb = tir.GraphBuilder({
            "x0": tir.TensorSpec((1, seq, DIM)),
            "x1": tir.TensorSpec((1, seq, DIM)),
            "x2": tir.TensorSpec((1, seq, DIM)),
            "valid": tir.TensorSpec((1,), "int32"),
            "current": tir.TensorSpec((1,), "int32"),
        })
        x0o, x1o, x2o, sh_m, kv_m = gb.call(m36, *gb.inputs, outputs=5)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"b36_body_t{seq}", "seg_tail",
            gb.build({"x0": x0o, "x1": x1o, "x2": x2o, "shared": sh_m, "kv36": kv_m}),
            bd.finish(), _llm_opts(2, jobs, opt_level=ol, flash_attention=2),
        ))
        bucket += 1

        # 2. b36_fin_b37_route
        bd = nn.ModelBindings()
        fin36 = bd.bind_model(CPUMoEFinishStage(), prefix="layers.36_fin")
        rt37 = bd.bind_model(CPUMoERouterStub(), prefix="layers.37_route")
        gb = tir.GraphBuilder({
            "x0": tir.TensorSpec((1, seq, DIM)),
            "x1": tir.TensorSpec((1, seq, DIM)),
            "x2": tir.TensorSpec((1, seq, DIM)),
            "shared": tir.TensorSpec((1, seq, DIM)),
            "routed_latent": tir.TensorSpec((1, seq, MOE_LATENT)),
        })
        x0m, x1m, x2m = gb.call(
            fin36, gb.input("x0"), gb.input("x1"), gb.input("x2"), gb.input("shared"), gb.input("routed_latent"), outputs=3
        )
        sc37, lat37 = gb.call(rt37, x0m, x1m, x2m, outputs=2)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"b36_fin_b37_route_t{seq}", "seg_tail",
            gb.build({"x0": x0m, "x1": x1m, "x2": x2m, "scores_37": sc37, "latent_37": lat37}),
            bd.finish(), _llm_opts(20, jobs, opt_level=ol, flash_attention=2),
        ))
        bucket += 1

        # 3. b37_body
        bd = nn.ModelBindings()
        m37 = bd.bind_model(B37BodyModel(seq), prefix="layers.37")
        gb = tir.GraphBuilder({
            "x0": tir.TensorSpec((1, seq, DIM)),
            "x1": tir.TensorSpec((1, seq, DIM)),
            "x2": tir.TensorSpec((1, seq, DIM)),
            "h37": tir.TensorSpec((1, 3, QKV_WIDTH)),
            "s37": tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)),
        })
        x0o, x1o, x2o, sh37, h37o, s37o = gb.call(m37, *gb.inputs, outputs=6)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"b37_body_t{seq}", "seg_tail",
            gb.build({"x0": x0o, "x1": x1o, "x2": x2o, "shared": sh37, "h37": h37o, "s37": s37o}),
            bd.finish(), _llm_opts(20, jobs, opt_level=ol, flash_attention=2),
        ))
        bucket += 1

        # 4. tail_head (b37_fin -> b38 -> b39 -> HeadSplit2!)
        bd = nn.ModelBindings()
        fin37 = bd.bind_model(CPUMoEFinishStage(), prefix="layers.37_fin")
        b38 = bd.bind_model(FusedGDPBlock(seq, "dense"), prefix="layers", logical_prefix=f"gdp_dense_t{seq}", indices=(38,))
        b39 = bd.bind_model(FusedGDPBlock(seq, "dense"), prefix="layers", logical_prefix=f"gdp_dense_t{seq}", indices=(39,))
        hd = bd.bind_model(ReadoutHeadSplit2(bits=head_bits), prefix="h")
        gb = tir.GraphBuilder({
            "x0": tir.TensorSpec((1, seq, DIM)),
            "x1": tir.TensorSpec((1, seq, DIM)),
            "x2": tir.TensorSpec((1, seq, DIM)),
            "shared": tir.TensorSpec((1, seq, DIM)),
            "routed_latent": tir.TensorSpec((1, seq, MOE_LATENT)),
            "h38": tir.TensorSpec((1, 3, QKV_WIDTH)),
            "s38": tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)),
            "h39": tir.TensorSpec((1, 3, QKV_WIDTH)),
            "s39": tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)),
        })
        x0, x1, x2 = gb.call(
            fin37, gb.input("x0"), gb.input("x1"), gb.input("x2"), gb.input("shared"), gb.input("routed_latent"), outputs=3
        )
        x0, x1, x2, h38o, s38o = gb.call(b38, x0, x1, x2, gb.input("h38"), gb.input("s38"), outputs=5)
        x0, x1, x2, h39o, s39o = gb.call(b39, x0, x1, x2, gb.input("h39"), gb.input("s39"), outputs=5)
        toks, hid, tap39 = gb.call(hd, x0, x1, x2, outputs=3)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"tail_head_t{seq}", "seg_tail",
            gb.build({"tokens": toks, "hidden": hid, "tap_39": tap39, "h38": h38o, "s38": s38o, "h39": h39o, "s39": s39o}),
            bd.finish(), _llm_opts(20, jobs, opt_level=ol, flash_attention=2),
        ))
        bucket += 1

    # 5. Zero-weight on-device GDP commit for tail GDP blocks (37, 38, 39)
    for w in VERIFY_WIDTHS:
        specs.append(_build_commit_spec("seg_tail", "seg_tail", f"tail_commit_w{w}", bucket, [37, 38, 39], w, jobs))
        bucket += 1

    # 6. Zero-extra-DDR 128K draft head (raw FP16 logits for 7-core NEON TopK(32) + Viterbi DP)
    bd = nn.ModelBindings()
    dh128 = bd.bind_model(DraftHead128kModel(bits=head_bits), prefix="h")
    gb = tir.GraphBuilder({"hidden": tir.TensorSpec((1, DRAFT_LEN, DIM))})
    res = gb.call(dh128, *gb.inputs, outputs=1)
    specs.append(CraftGraphSpec(
        "seg_tail", bucket, f"draft_head_128k_t{DRAFT_LEN}", "seg_tail",
        gb.build({"logits": res}), bd.finish(), _llm_opts(20, jobs, opt_level=2, flash_attention=2),
    ))
    bucket += 1

    # 7. Full-vocab T=1 draft head (shares h0+h1, 0 extra DDR, for optional --mtp)
    bd = nn.ModelBindings()
    dh1 = bd.bind_model(DraftHeadFullModel(bits=head_bits), prefix="h")
    gb = tir.GraphBuilder({"hidden": tir.TensorSpec((1, 1, DIM))})
    res = gb.call(dh1, *gb.inputs, outputs=1)
    specs.append(CraftGraphSpec(
        "seg_tail", bucket, "draft_head_t1", "seg_tail",
        gb.build({"tokens": res}), bd.finish(), _llm_opts(20, jobs, opt_level=3, flash_attention=2),
    ))
    bucket += 1

    # 8. Optional 1M-ctx sparse DSA pre/post for block 36
    if with_sparse:
        bd = nn.ModelBindings()
        pre = bd.bind_model(B36SparsePreModel(), prefix="layers.36")
        gb = tir.GraphBuilder({
            "x0": tir.TensorSpec((1, 1, DIM)),
            "x1": tir.TensorSpec((1, 1, DIM)),
            "x2": tir.TensorSpec((1, 1, DIM)),
        })
        q, kvk, qi, wi = gb.call(pre, *gb.inputs, outputs=4)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, "b36_sp_pre_t1", "seg_tail",
            gb.build({"q": q, "kv_kidx": kvk, "q_idx": qi, "w_idx": wi}),
            bd.finish(), _llm_opts(20, jobs, opt_level=3, flash_attention=2),
        ))
        bucket += 1

        bd = nn.ModelBindings()
        post = bd.bind_model(B36SparsePostModel(), prefix="layers.36")
        gb = tir.GraphBuilder({
            "x0": tir.TensorSpec((1, 1, DIM)),
            "x1": tir.TensorSpec((1, 1, DIM)),
            "x2": tir.TensorSpec((1, 1, DIM)),
            "q": tir.TensorSpec((1, 1, N_HEADS * HEAD_DIM)),
            "ks": tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM)),
            "vs": tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM)),
            "mask": tir.TensorSpec((1, 1, 1, DSA_TOPK)),
        })
        x0m, x1m, x2m, sh_m = gb.call(post, *gb.inputs, outputs=4)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, "b36_sp_post_t1", "seg_tail",
            gb.build({"x0": x0m, "x1": x1m, "x2": x2m, "shared": sh_m}),
            bd.finish(), _llm_opts(20, jobs, opt_level=3, flash_attention=2),
        ))

    return specs


def _build_dflash2_fc_specs(jobs: int) -> list[CraftGraphSpec]:
    specs = []
    for seq in (1, *VERIFY_WIDTHS):
        bd = nn.ModelBindings()
        m = bd.bind_model(DFlash2FCModel(seq), prefix="df")
        gb = tir.GraphBuilder({"taps": tir.TensorSpec((1, seq, 5 * DIM))})
        res = gb.call(m, *gb.inputs, outputs=1)
        specs.append(CraftGraphSpec(
            "dflash2_fc", seq, f"dflash2_fc_t{seq}", "dflash2_fc",
            gb.build({"features": res}), bd.finish(), _llm_opts(2, jobs, opt_level=2),
        ))
    return specs


def _build_dflash2_body_specs(jobs: int) -> list[CraftGraphSpec]:
    bd = nn.ModelBindings()
    m = bd.bind_model(DFlash2BodyModel(), prefix="df")
    gb = tir.GraphBuilder({
        "x": tir.TensorSpec((1, DFLASH_BLOCK, DIM)),
        "context": tir.TensorSpec((1, DFLASH_CONTEXT, DIM)),
        "cos": tir.TensorSpec((1, 1, DFLASH_TOTAL, DFLASH_HEAD_DIM)),
        "sin": tir.TensorSpec((1, 1, DFLASH_TOTAL, DFLASH_HEAD_DIM)),
        "mask": tir.TensorSpec((1, 1, DFLASH_BLOCK, DFLASH_TOTAL)),
    })
    h, g = gb.call(m, *gb.inputs, outputs=2)
    return [CraftGraphSpec(
        "dflash2_body", DFLASH_BLOCK, "dflash2_body", "dflash2_body",
        gb.build({"hidden": h, "gate": g}), bd.finish(), _llm_opts(DFLASH_LAYERS, jobs, opt_level=2),
    )]


def _export_component(
    name: str, tensors: dict[str, torch.Tensor], spec_fn, output_dir: Path, cache_dir: Path, *, pack_jobs: int = 2
):
    out = output_dir / name
    if (out / "weights.bin.json").is_file():
        print(f"[skip] {name} already exported", flush=True)
        return
    t0 = time.time()
    with TemporaryDirectory(prefix=f"m5v3_{name}_") as tmp:
        ckpt = Path(tmp) / "ckpt"
        ckpt.mkdir()
        save_file(tensors, ckpt / "model.safetensors")
        pipe = Mistral5Pipe(spec_fn, model_dir=ckpt, model_name=name)
        specs, compiled, resolvers = pipe.compile(cache_dir=cache_dir, max_concurrent=1)
        pipe.materialize_bundle(specs=specs, compiled=compiled, resolvers=resolvers, output_dir=out, jobs=pack_jobs)
    w_gb = (out / "weights.bin").stat().st_size / 1e9 if (out / "weights.bin").is_file() else 0.0
    print(f"[done] {name}: weights.bin={w_gb:.3f} GB in {time.time() - t0:.1f}s", flush=True)


def _export_sharded_component(name: str, shard_iter, spec_fn, output_dir: Path, cache_dir: Path, *, pack_jobs: int = 2):
    """Write one block shard at a time into model.safetensors.index.json so peak RAM stays ~7 GiB."""
    out = output_dir / name
    if (out / "weights.bin.json").is_file():
        print(f"[skip] {name} already exported", flush=True)
        return
    t0 = time.time()
    with TemporaryDirectory(prefix=f"m5v3_{name}_") as tmp:
        ckpt = Path(tmp) / "ckpt"
        ckpt.mkdir()
        weight_map: dict[str, str] = {}
        for shard_name, tensors in shard_iter():
            save_file(tensors, ckpt / shard_name)
            for k in tensors:
                weight_map[k] = shard_name
            del tensors
        (ckpt / "model.safetensors.index.json").write_text(json.dumps({"weight_map": weight_map}))
        pipe = Mistral5Pipe(spec_fn, model_dir=ckpt, model_name=name)
        specs, compiled, resolvers = pipe.compile(cache_dir=cache_dir, max_concurrent=1)
        pipe.materialize_bundle(specs=specs, compiled=compiled, resolvers=resolvers, output_dir=out, jobs=pack_jobs)
    w_gb = (out / "weights.bin").stat().st_size / 1e9 if (out / "weights.bin").is_file() else 0.0
    print(f"[done] {name}: weights.bin={w_gb:.3f} GB in {time.time() - t0:.1f}s", flush=True)


def export_dflash2(dflash_dir: Path, output_dir: Path, cache_dir: Path, jobs: int):
    validate_dflash2(dflash_dir)
    raw: dict[str, torch.Tensor] = {}
    with safe_open(dflash_dir / "model.safetensors", framework="pt") as f:
        for k in f.keys():
            raw[k] = f.get_tensor(k)

    _export_component(
        "dflash2_fc",
        {
            "df.fc.weight": raw["fc.weight"].to(torch.float16).contiguous(),
            "df.hidden_norm.weight": raw["hidden_norm.weight"].to(torch.float16).contiguous(),
        },
        lambda: _build_dflash2_fc_specs(jobs),
        output_dir,
        cache_dir,
    )

    body_tensors: dict[str, torch.Tensor] = {
        "df.norm.weight": raw["norm.weight"].to(torch.float16).contiguous(),
        "df.hidden_projection.weight": raw["candidate_selector.hidden_projection.weight"].to(torch.float16).contiguous(),
    }
    for i in range(DFLASH_LAYERS):
        src, dst = f"layers.{i}", f"df.layers.{i}"
        for k in (
            "input_layernorm.weight", "post_attention_layernorm.weight",
            "attention_conv.base_kernel", "attention_conv.kernel_projection.weight",
            "mlp_conv.base_kernel", "mlp_conv.kernel_projection.weight",
        ):
            body_tensors[f"{dst}.{k}"] = raw[f"{src}.{k}"].to(torch.float16).contiguous()
        for k in ("q_proj.weight", "k_proj.weight", "v_proj.weight", "o_proj.weight", "q_norm.weight", "k_norm.weight"):
            body_tensors[f"{dst}.{k}"] = raw[f"{src}.self_attn.{k}"].to(torch.float16).contiguous()
        for k in ("gate_proj.weight", "up_proj.weight", "down_proj.weight"):
            body_tensors[f"{dst}.{k}"] = raw[f"{src}.mlp.{k}"].to(torch.float16).contiguous()
    _export_component("dflash2_body", body_tensors, lambda: _build_dflash2_body_specs(jobs), output_dir, cache_dir)

    # Save 128K FP16 CandidateSelector codebooks (128 MiB Host RAM) for parallel NEON Viterbi DP
    sel_out = output_dir / "dflash2_selector_128k.safetensors"
    if not sel_out.is_file():
        save_file({
            "predecessor_codebook": raw["candidate_selector.predecessor_codebook"][:HALF_VOCAB].to(torch.float16).contiguous(),
            "successor_codebook": raw["candidate_selector.successor_codebook"][:HALF_VOCAB].to(torch.float16).contiguous(),
        }, sel_out)
        print(f"[done] dflash2_selector_128k.safetensors ({sel_out.stat().st_size / 1e6:.1f} MB)", flush=True)
    shutil.copy2(dflash_dir / "config.json", output_dir / "dflash2_config.json")


def export_mtp(reader: ShardReader, output_dir: Path, cache_dir: Path, jobs: int):
    p = "mtp_layers.0"
    need = [
        "mtp_norm_e.weight", "mtp_norm_h.weight", "mtp_linear.weight", "mtp_norm.weight",
        f"{p}.attention_norm.weight",
        f"{p}.attention.wq.weight", f"{p}.attention.wk.weight", f"{p}.attention.wv.weight", f"{p}.attention.wo.weight",
        f"{p}.attention.indexer.q_input_norm.weight", f"{p}.attention.indexer.q_input_norm.bias",
        f"{p}.attention.indexer.wq_b.weight", f"{p}.attention.indexer.wk.weight",
        f"{p}.attention.indexer.k_norm.weight", f"{p}.attention.indexer.k_norm.bias",
        f"{p}.attention.indexer.weights_proj.weight",
        f"{p}.shortcut_moe_pre_norm.weight", f"{p}.gate.weight", f"{p}.router_biases",
        f"{p}.routed_expert_down_proj.weight", f"{p}.routed_expert_norm.weight", f"{p}.routed_expert_up_proj.weight",
        f"{p}.ffn_norm.weight", f"{p}.shared_experts.w1.weight", f"{p}.shared_experts.w2.weight",
    ]
    raw = reader.read_many(need)
    f16 = lambda k: raw[k].to(torch.float16).contiguous()
    w1, w2 = reader.stack_mxfp4_experts(p)
    pre = {
        "m.norm_e.weight": f16("mtp_norm_e.weight"),
        "m.norm_h.weight": f16("mtp_norm_h.weight"),
        "m.eh_proj.weight": f16("mtp_linear.weight"),
        "m.attn_norm.weight": f16(f"{p}.attention_norm.weight"),
        "m.wqkv.weight": torch.cat([f16(f"{p}.attention.wq.weight"), f16(f"{p}.attention.wk.weight"), f16(f"{p}.attention.wv.weight")], dim=0).contiguous(),
        "m.idx_q_norm.weight": f16(f"{p}.attention.indexer.q_input_norm.weight"),
        "m.idx_q_norm.bias": f16(f"{p}.attention.indexer.q_input_norm.bias"),
        "m.idx_wq_b.weight": f16(f"{p}.attention.indexer.wq_b.weight"),
        "m.idx_wk.weight": f16(f"{p}.attention.indexer.wk.weight"),
        "m.idx_k_norm.weight": f16(f"{p}.attention.indexer.k_norm.weight"),
        "m.idx_k_norm.bias": f16(f"{p}.attention.indexer.k_norm.bias"),
        "m.idx_weights.weight": f16(f"{p}.attention.indexer.weights_proj.weight"),
        "m.shortcut_norm.weight": f16(f"{p}.shortcut_moe_pre_norm.weight"),
        "m.routed.gate_down.weight": torch.cat([f16(f"{p}.gate.weight"), f16(f"{p}.routed_expert_down_proj.weight")], dim=0).contiguous(),
        "m.routed.router_biases": f16(f"{p}.router_biases"),
        "m.routed.expert_norm.weight": f16(f"{p}.routed_expert_norm.weight"),
        "m.routed.up.weight": f16(f"{p}.routed_expert_up_proj.weight"),
        "m.routed.moe.up.weight": w1,
        "m.routed.moe.down.weight": w2,
    }
    post = {
        "m.wo.weight": f16(f"{p}.attention.wo.weight"),
        "m.ffn_norm.weight": f16(f"{p}.ffn_norm.weight"),
        "m.shared.w1.weight": f16(f"{p}.shared_experts.w1.weight"),
        "m.shared.w2.weight": f16(f"{p}.shared_experts.w2.weight"),
        "m.mtp_norm.weight": f16("mtp_norm.weight"),
    }

    def pre_specs():
        bd = nn.ModelBindings()
        m = bd.bind_model(MTPPreModel(), prefix="m")
        gb = tir.GraphBuilder({"embed": tir.TensorSpec((1, 1, DIM)), "hidden": tir.TensorSpec((1, 1, DIM))})
        res = gb.call(m, *gb.inputs, outputs=6)
        return [CraftGraphSpec(
            "mtp_pre", 1, "mtp_pre", "mtp_pre",
            gb.build({"res": res[0], "routed_out": res[1], "q": res[2], "kv_kidx": res[3], "q_idx": res[4], "w_idx": res[5]}),
            bd.finish(), _llm_opts(2, jobs, opt_level=2),
        )]

    def post_specs():
        bd = nn.ModelBindings()
        m = bd.bind_model(MTPPostModel(), prefix="m")
        gb = tir.GraphBuilder({
            "res": tir.TensorSpec((1, 1, DIM)),
            "routed_out": tir.TensorSpec((1, 1, DIM)),
            "q": tir.TensorSpec((1, 1, N_HEADS * HEAD_DIM)),
            "ks": tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM)),
            "vs": tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM)),
            "mask": tir.TensorSpec((1, 1, 1, DSA_TOPK)),
        })
        res = gb.call(m, *gb.inputs, outputs=2)
        return [CraftGraphSpec(
            "mtp_post", 1, "mtp_post", "mtp_post",
            gb.build({"hidden": res[0], "res": res[1]}),
            bd.finish(), _llm_opts(2, jobs, opt_level=2),
        )]

    _export_component("mtp_pre", pre, pre_specs, output_dir, cache_dir)
    _export_component("mtp_post", post, post_specs, output_dir, cache_dir)


def export_model(
    source: Path,
    output: Path,
    *,
    dflash2: Path | None = None,
    with_mtp: bool = False,
    with_sparse: bool = True,
    head_bits: int = 4,
    cache_dir: Path | None = None,
    jobs: int = 8,
    pack_jobs: int = 1,
    only_segments: set[str] | None = None,
):
    validate_checkpoint(source)
    output.mkdir(parents=True, exist_ok=True)
    cache = cache_dir or (output.parent / ".mistral5_v3_craft_cache")
    cache.mkdir(parents=True, exist_ok=True)
    reader = ShardReader(source)
    all_specs = build_block_specs()

    if not (output / "tok_embeddings.safetensors").is_file():
        print("[prep] saving host tok_embeddings.safetensors ...", flush=True)
        emb = reader.read_many(["tok_embeddings.weight"])["tok_embeddings.weight"].contiguous()
        save_file({"tok_embeddings.weight": emb}, output / "tok_embeddings.safetensors")

    readout_logit = reader.read_many(["wide_residual_readout.read_logit"])["wide_residual_readout.read_logit"]
    save_file({"readout_logit": readout_logit.to(torch.float16).contiguous()}, output / "readout_logit.safetensors")

    if not (output / "mxfp4_cpu_experts.safetensors").is_file():
        print("[prep] packing native OCP MXFP4 CPU experts (blocks 36 & 37) ...", flush=True)
        cpu_tensors: dict[str, torch.Tensor] = {}
        for bidx in CPU_MOE_BLOCKS:
            sub = f"layers.{all_specs[bidx].mixer_sublayer}"
            packed = reader.stack_raw_mxfp4_experts(sub)
            for k, v in packed.items():
                cpu_tensors[f"b{bidx}.{k}"] = v
            rb = reader.read_many([f"{sub}.router_biases"])[f"{sub}.router_biases"].float().contiguous()
            cpu_tensors[f"b{bidx}.router_biases"] = rb
        save_file(cpu_tensors, output / "mxfp4_cpu_experts.safetensors")

    shutil.copy2(source / "params.json", output / "params.json")
    shutil.copy2(source / "tekken.json", output / "tekken.json")

    for seg_name, b_indices, append_b36 in SEGMENTS:
        if only_segments is not None and seg_name not in only_segments:
            continue
        if (output / seg_name / "weights.bin.json").is_file():
            print(f"[skip] {seg_name} already exported", flush=True)
            continue
        print(f"[extract] {seg_name} (blocks {b_indices[0]}..{b_indices[-1]}) ...", flush=True)

        def _shards(bi_list=b_indices, ab=append_b36):
            tap_saved = False
            for bi in bi_list:
                t = extract_fused_block_tensors(reader, all_specs[bi], f"layers.{bi}", include_npu_moe=True)
                if bi in DFLASH_TAPS and not tap_saved:
                    _put_read(t, "tap_ro.readout", readout_logit)
                    tap_saved = True
                yield f"block_{bi:02d}.safetensors", t
            if ab:
                p36 = f"layers.{all_specs[36].mixer_sublayer}"
                r36 = reader.read_many([
                    f"{p36}.shortcut_moe_reader.read_logit",
                    f"{p36}.shortcut_moe_pre_norm.weight",
                    f"{p36}.gate.weight",
                    f"{p36}.routed_expert_down_proj.weight",
                ])
                f16 = lambda k: r36[k].to(torch.float16).contiguous()
                b36_t: dict[str, torch.Tensor] = {
                    "layers.36_route.shortcut_norm.weight": f16(f"{p36}.shortcut_moe_pre_norm.weight"),
                    "layers.36_route.gate_down.weight": torch.cat([
                        f16(f"{p36}.gate.weight"), f16(f"{p36}.routed_expert_down_proj.weight"),
                    ], dim=0).contiguous(),
                }
                _put_read(b36_t, "layers.36_route.shortcut_read", r36[f"{p36}.shortcut_moe_reader.read_logit"])
                yield "b36_route.safetensors", b36_t

        _export_sharded_component(
            seg_name,
            _shards,
            lambda sn=seg_name, bi=b_indices, ab=append_b36: _build_segment_specs(
                sn, bi, all_specs, append_b36_route=ab, with_sparse=with_sparse, jobs=jobs
            ),
            output,
            cache,
            pack_jobs=pack_jobs,
        )

    if only_segments is None or "seg_tail" in only_segments:
        if not (output / "seg_tail" / "weights.bin.json").is_file():
            print("[extract] seg_tail (blocks 36..39 + HeadSplit2 + 128K draft head) ...", flush=True)
            tail_tensors: dict[str, torch.Tensor] = {}
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[36], "layers.36", include_npu_moe=False))
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[37], "layers.37", include_npu_moe=False))
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[38], "layers.38", include_npu_moe=True))
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[39], "layers.39", include_npu_moe=True))
            hraw = reader.read_many(["wide_residual_readout.read_logit", "norm.weight", "output.weight"])
            _put_read(tail_tensors, "h.readout", hraw["wide_residual_readout.read_logit"])
            tail_tensors["h.norm.weight"] = hraw["norm.weight"].to(torch.float16).contiguous()
            out_w = hraw["output.weight"].to(torch.float16)
            tail_tensors["h.h0.weight"] = out_w[:HALF_VOCAB].contiguous()
            tail_tensors["h.h1.weight"] = out_w[HALF_VOCAB:].contiguous()
            for k in list(tail_tensors.keys()):
                if k.startswith("layers.36_route."):
                    del tail_tensors[k]
            _export_component(
                "seg_tail",
                tail_tensors,
                lambda: _build_tail_specs(head_bits, with_sparse=with_sparse, jobs=jobs),
                output,
                cache,
                pack_jobs=pack_jobs,
            )
            del tail_tensors

    if dflash2 is not None and (only_segments is None or "dflash2" in only_segments):
        export_dflash2(dflash2, output, cache, jobs)
    if with_mtp and (only_segments is None or "mtp" in only_segments):
        export_mtp(reader, output, cache, jobs)

    components = {}
    weight_packages = {}
    for sub in sorted(output.iterdir()):
        if not sub.is_dir() or not (sub / "weights.bin.json").is_file():
            continue
        weight_packages[sub.name] = {"index": f"{sub.name}/weights.bin.json", "data": f"{sub.name}/weights.bin"}
        hmms = sorted(sub.glob("*_graph.strip.hmm"))
        components[sub.name] = [{"active_hmm": f"{sub.name}/{h.name}"} for h in hmms]
    manifest = {
        "model_type": "mistral5_nano",
        "format_version": 3,
        "context_length": 1048576,
        "verify_width": VERIFY_WIDTH,
        "verify_widths": list(VERIFY_WIDTHS),
        "head_bits": head_bits,
        "cpu_moe_blocks": list(CPU_MOE_BLOCKS),
        "has_sparse_long_ctx": with_sparse,
        "has_dflash2": dflash2 is not None,
        "has_mtp": with_mtp,
        "weight_packages": weight_packages,
        "components": components,
    }
    (output / "artifacts.json").write_text(json.dumps(manifest, indent=2))
    (output / "config.json").write_text(json.dumps({
        "model_type": "mistral5_nano",
        "format_version": 3,
        "max_context": 1048576,
        "verify_width": VERIFY_WIDTH,
        "verify_widths": list(VERIFY_WIDTHS),
        "head_bits": head_bits,
        "has_dflash2": dflash2 is not None,
        "has_mtp": with_mtp,
    }, indent=2))
    here = Path(__file__).resolve().parent
    for fname in ("spec.py", "run.py", "mxfp4_moe.c"):
        if (here / fname).is_file():
            shutil.copy2(here / fname, output / fname)
    print(f"[export complete] {output} ({len(components)} components)", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--dflash2", type=Path, default=None)
    ap.add_argument("--mtp", action="store_true")
    ap.add_argument("--no-sparse", action="store_true", help="Skip 1M-ctx sparse-DSA graphs (keep pos<=2048 only)")
    ap.add_argument("--head-bits", type=int, default=4, choices=(4, 8))
    ap.add_argument("--cache-dir", type=Path, default=None)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--pack-jobs", type=int, default=1, help="Parallel workers during weight packing (1 keeps RAM minimal)")
    ap.add_argument("--segments", type=str, default=None, help="Comma-separated segments (e.g. seg_4,seg_tail)")
    args = ap.parse_args()
    only = {s.strip() for s in args.segments.split(",") if s.strip()} if args.segments else None
    export_model(
        args.source,
        args.output,
        dflash2=args.dflash2,
        with_mtp=args.mtp,
        with_sparse=not args.no_sparse,
        head_bits=args.head_bits,
        cache_dir=args.cache_dir,
        jobs=args.jobs,
        pack_jobs=args.pack_jobs,
        only_segments=only,
    )


if __name__ == "__main__":
    main()
