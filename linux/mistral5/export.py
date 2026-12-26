"""Max-bandwidth super-graph exporter for Mistral 5 Nano (NemoChonk-Nano-95B-A7B) + DFlash2 + optional MTP.

Architecture for Houmo XH2A (47.875 GiB NPU DDR, 126 GB/s W8 / 96 GB/s W4) + 8x Cortex-A720 (30.6 GB/s MXFP4):
  - 4 NPU super-graphs (seg_0..seg_3) covering blocks 0..35 (26 resident W4A8 SSFP4 MoE layers, ~44.1 GiB)
    with fused projections (wqkv_gate, w_decay_beta, qkv_conv, gate_down, wqkv), on-NPU KVCache(2048) +
    FlashAttention for pos <= 2048, and shared-weight sparse-DSA graphs for 1M context (pos > 2048).
  - seg_tail covering blocks 36..39 + lm_head (~0.77 GiB W4A8 head or ~1.17 GiB W8A8 head):
    blocks 36 & 37 routed MXFP4 experts (3.00 GiB native packed MXFP4 in Host RAM) run on the 8 ARMv9 big
    cores via libmxfp4_moe.so overlapped in hardware parallelism with NPU execution of b36_body & b37_body.
  - DFlash2 5-layer drafter (~0.41 GiB) + optional native MTP.
  - Total NPU DDR weights: ~45.3 GiB / 47.875 GiB (100% resident, zero PCIe weight streaming).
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
    reduce_sum,
    relu,
    reshape,
    rsqrt,
    sigmoid,
    silu,
    softmax,
    softplus,
    tanh,
    transpose,
)
from tiiny_craft.ops._lut import _moe_table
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
    NUM_RESIDUALS,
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
VERIFY_WIDTH = 8

QKV_WIDTH = GDP_Q_WIDTH + GDP_K_WIDTH + GDP_V_WIDTH  # 16896
QKV_GATE_WIDTH = QKV_WIDTH + GDP_OUT_WIDTH           # 18432
DECAY_BETA_WIDTH = GDP_HEADS + GDP_HEADS * GDP_HOUSEHOLDER  # 96
DSA_QKV_WIDTH = (N_HEADS + 2) * HEAD_DIM             # 4608
DSA_KV_KIDX_WIDTH = 2 * HEAD_DIM + DSA_IDX_DIM       # 640

# Segment boundaries across blocks 0..35 (26 resident MoE layers, 1 DSA & 3-4 MoE per WeightPackage)
SEGMENTS: list[tuple[str, list[int], bool]] = [
    ("seg_0a", list(range(0, 7)), False),    # 3 MoE (b03..05), DSA b03, tap 0
    ("seg_0b", list(range(7, 12)), False),   # 4 MoE (b07..10), DSA b07, tap 10
    ("seg_1a", list(range(12, 17)), False),  # 4 MoE (b12..15), DSA b12
    ("seg_1b", list(range(17, 22)), False),  # 4 MoE (b17..20), DSA b17, tap 19
    ("seg_2a", list(range(22, 27)), False),  # 4 MoE (b22..25), DSA b22
    ("seg_2b", list(range(27, 32)), False),  # 4 MoE (b27..30), DSA b27, tap 29
    ("seg_3", list(range(32, 36)), True),    # 3 MoE (b32..34), DSA b32, + b36 router stub
]
CPU_MOE_BLOCKS = (36, 37)


def _llm_opts(num_layers: int, jobs: int, *, flash_attention: int = 2) -> tir.BuildOptions:
    # Keep subgraph_repeat_hint & flash_attention constant across segments so identical
    # block kernels (gdp_moe, gdp_only, gdp_dense, dsa_flash_moe) hit the hmcc cache 100%!
    del num_layers
    return default_llm_build_options(
        num_layers=20,
        cache_hmfp=True,
        jobs=jobs,
        flash_attention=flash_attention,
        opt_level=2,
        subgraph_level=0,
        intrinsic_mode=True,
        loop_layout=None,
    )


def clamped_relu2_lut() -> Tensor:
    return _moe_table(lambda x: np.maximum(CLAMP_SCALE * np.tanh(x / CLAMP_SCALE), 0.0) ** 2)


def clamped_relu2_op(x: Tensor) -> Tensor:
    c = mul(tanh(mul(x, 1.0 / CLAMP_SCALE)), CLAMP_SCALE)
    r = relu(c)
    return mul(r, r)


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


class WideReadMod(nn.Module):
    def __init__(self):
        self.read_logit = nn.Parameter((NUM_RESIDUALS,))

    def forward(self, streams: Tensor) -> Tensor:
        w = reshape(sigmoid(self.read_logit.value()), (1, 1, NUM_RESIDUALS, 1))
        return reduce_sum(mul(streams, w), dim=2)


class WideWriteMod(nn.Module):
    def __init__(self, seq: int):
        self.seq = seq
        self.write_logit = nn.Parameter((NUM_RESIDUALS,))
        self.retention_logit = nn.Parameter((NUM_RESIDUALS,))

    def forward(self, streams: Tensor, update: Tensor) -> Tensor:
        w = mul(reshape(sigmoid(self.write_logit.value()), (1, 1, NUM_RESIDUALS, 1)), 2.0)
        ret = add(mul(reshape(sigmoid(mul(self.retention_logit.value(), -1.0)), (1, 1, NUM_RESIDUALS, 1)), -WIDE_MAX_FORGET), 1.0)
        return add(mul(streams, ret), mul(reshape(update, (1, self.seq, 1, DIM)), w))


class DenseFFNSublayer(nn.Module):
    def __init__(self, hidden: int, bits: int = 8):
        self.w1 = nn.Linear(DIM, hidden, bits=bits, bias=False)
        self.w2 = nn.Linear(hidden, DIM, bits=bits, bias=False)

    def forward(self, x: Tensor) -> Tensor:
        return self.w2(clamped_relu2_op(self.w1(x)))


class FusedGDPSublayer(nn.Module):
    """Fused GDP: merged wqkv_gate (W4A8) + w_decay_beta (W8A8) + single qkv_conv + flat 4D GDR scan."""

    def __init__(self, seq: int, bits: int = 4):
        self.seq = seq
        self.wqkv_gate = nn.Linear(DIM, QKV_GATE_WIDTH, bits=bits, bias=False)
        self.w_decay_beta = nn.Linear(DIM, DECAY_BETA_WIDTH, bits=8, bias=False)
        self.wo = nn.Linear(GDP_OUT_WIDTH, DIM, bits=bits, bias=False)
        self.qkv_conv = nn.Parameter((QKV_WIDTH, 4))
        self.A_log = nn.Parameter((GDP_HEADS,))
        self.dt_bias = nn.Parameter((GDP_HEADS,))
        self.o_norm_w = nn.Parameter((GDP_HEADS, GDP_V_DIM))
        self.norm_l2 = Normalization(p=2, dim=-1, eps=1e-6)
        self.scan = GDRRecurrentScan()

    def forward(self, x: Tensor, qkv_hist: Tensor, state: Tensor):
        t = self.seq
        qkvg = self.wqkv_gate(x)
        qkv = Slice(2, 0, QKV_WIDTH)(qkvg)
        gate = Slice(2, QKV_WIDTH, QKV_GATE_WIDTH)(qkvg)

        w = self.qkv_conv.value()
        win = concat((qkv_hist, transpose(qkv, (0, 2, 1))), dim=2)
        c = mul(Slice(2, 0, t)(win), reshape(Slice(1, 0, 1)(w), (1, QKV_WIDTH, 1)))
        for i in range(1, 4):
            c = add(c, mul(Slice(2, i, i + t)(win), reshape(Slice(1, i, i + 1)(w), (1, QKV_WIDTH, 1))))
        qkv_act = silu(transpose(c, (0, 2, 1)))
        hist_out = win if t > 1 else Slice(2, 1, 4)(win)

        q_raw = Slice(2, 0, GDP_Q_WIDTH)(qkv_act)
        k_raw = Slice(2, GDP_Q_WIDTH, GDP_Q_WIDTH + GDP_K_WIDTH)(qkv_act)
        v_raw = Slice(2, GDP_Q_WIDTH + GDP_K_WIDTH, QKV_WIDTH)(qkv_act)

        db = self.w_decay_beta(x)
        decay_logit = Slice(2, 0, GDP_HEADS)(db)
        beta_logit = Slice(2, GDP_HEADS, DECAY_BETA_WIDTH)(db)

        s = state
        if t == 1:
            q = mul(self.norm_l2(reshape(q_raw, (1, GDP_HEADS, 1, GDP_K_DIM))), GDP_K_DIM**-0.5)
            k4 = self.norm_l2(reshape(k_raw, (1, GDP_HEADS, GDP_HOUSEHOLDER, GDP_K_DIM)))
            v4 = reshape(v_raw, (1, GDP_HEADS, GDP_HOUSEHOLDER, GDP_V_DIM))
            b4 = sigmoid(reshape(beta_logit, (1, GDP_HEADS, GDP_HOUSEHOLDER)))
            a_exp = exp(reshape(self.A_log.value(), (1, GDP_HEADS, 1)))
            g0 = mul(mul(a_exp, softplus(add(reshape(decay_logit, (1, GDP_HEADS, 1)), reshape(self.dt_bias.value(), (1, GDP_HEADS, 1))))), -1.0)
            g_zero = mul(g0, 0.0)
            for step in range(GDP_HOUSEHOLDER):
                s = self.scan(q, Slice(2, step, step + 1)(k4), Slice(2, step, step + 1)(v4), g0 if step == 0 else g_zero, Slice(2, step, step + 1)(b4), s)
            core = transpose(matmul(q, s), (0, 2, 1, 3))
            snaps = None
        else:
            q = mul(self.norm_l2(reshape(q_raw, (1, t, GDP_HEADS, GDP_K_DIM))), GDP_K_DIM**-0.5)
            k = self.norm_l2(reshape(k_raw, (1, t, GDP_HEADS, GDP_HOUSEHOLDER, GDP_K_DIM)))
            v = reshape(v_raw, (1, t, GDP_HEADS, GDP_HOUSEHOLDER, GDP_V_DIM))
            beta = sigmoid(reshape(beta_logit, (1, t, GDP_HEADS, GDP_HOUSEHOLDER)))
            a_exp = exp(reshape(self.A_log.value(), (1, 1, GDP_HEADS)))
            g_all = mul(mul(a_exp, softplus(add(decay_logit, reshape(self.dt_bias.value(), (1, 1, GDP_HEADS))))), -1.0)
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
                    s = self.scan(q_ti, Slice(2, step, step + 1)(k_ti), Slice(2, step, step + 1)(v_ti), g0 if step == 0 else g_zero, Slice(2, step, step + 1)(b_ti), s)
                cores.append(transpose(matmul(q_ti, s), (0, 2, 1, 3)))
                snap_list.append(reshape(s, (1, 1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)))
            core = concat(tuple(cores), dim=1)
            snaps = concat(tuple(snap_list), dim=1)

        gated = mul(core, silu(reshape(gate, (1, t, GDP_HEADS, GDP_V_DIM))))
        inv_rms = rsqrt(add(mul(reduce_sum(mul(gated, gated), dim=3, keepdim=True), 1.0 / GDP_V_DIM), NORM_EPS))
        normed = mul(mul(gated, inv_rms), reshape(self.o_norm_w.value(), (1, 1, GDP_HEADS, GDP_V_DIM)))
        return self.wo(reshape(normed, (1, t, GDP_OUT_WIDTH))), hist_out, s, snaps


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
        scores = sigmoid(Slice(2, 0, MOE_EXPERTS)(gd))
        latent = Slice(2, MOE_EXPERTS, MOE_EXPERTS + MOE_LATENT)(gd)
        keys = add(scores, reshape(self.router_biases.value(), (1, 1, MOE_EXPERTS)))
        _, topk_ids = TopK(MOE_TOPK)(keys)
        routed = mul(self.moe(latent, scores, selected_experts=topk_ids), MOE_ROUTED_SCALE)
        return self.up(self.expert_norm(routed))


class FusedGDPBlock(nn.Model):
    """Fused GDP block (ffn_type in {'none', 'dense', 'moe'}) for super-graph chaining."""

    def __init__(self, seq: int, ffn_type: str):
        self.seq = seq
        self.ffn_type = ffn_type
        self.attn_read = WideReadMod()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.gdp = FusedGDPSublayer(seq, bits=4)
        self.attn_write = WideWriteMod(seq)
        if ffn_type == "dense":
            self.ffn_read = WideReadMod()
            self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
            self.ffn = DenseFFNSublayer(HIDDEN_DIM, bits=8)
            self.ffn_write = WideWriteMod(seq)
        elif ffn_type == "moe":
            self.shortcut_read = WideReadMod()
            self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
            self.routed = FusedRoutedMoE()
            self.ffn_read = WideReadMod()
            self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
            self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)
            self.ffn_write = WideWriteMod(seq)

    def forward(
        self, streams: Tensor, qkv_hist: Tensor, state: Tensor
    ) -> tuple[Tensor, Tensor, Tensor]:
        routed_out = None
        if self.ffn_type == "moe":
            routed_out = self.routed(self.shortcut_norm(self.shortcut_read(streams)))
        gdp_out, hist_out, st_out, snaps = self.gdp(self.attn_norm(self.attn_read(streams)), qkv_hist, state)
        streams = self.attn_write(streams, gdp_out)
        if self.ffn_type == "dense":
            streams = self.ffn_write(streams, self.ffn(self.ffn_norm(self.ffn_read(streams))))
        elif self.ffn_type == "moe":
            shared_out = self.shared(self.ffn_norm(self.ffn_read(streams)))
            streams = self.ffn_write(streams, add(routed_out, shared_out))
        return streams, hist_out, (snaps if self.seq > 1 else st_out)


class FusedDSAFlashMoEBlock(nn.Model):
    """On-NPU KVCache(2048) + FlashAttention DSA (W8A8) + 512-expert MoE + Shared (pos <= 2048)."""

    def __init__(self, seq: int):
        self.seq = seq
        self.attn_read = WideReadMod()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.cache = nn.KVCache(axis=2, need_align=True, write_back=True)
        self.attention = FlashAttention(
            num_heads=N_HEADS, num_kv_heads=1, is_causal=True,
            q_bits=8, k_bits=8, v_bits=8, p_bits=8,
        )
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteMod(seq)
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.shortcut_read = WideReadMod()
        self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.routed = FusedRoutedMoE()
        self.ffn_read = WideReadMod()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)
        self.ffn_write = WideWriteMod(seq)

    def forward(
        self, streams: Tensor, valid: Tensor, current: Tensor, ports: CachePorts[Tensor]
    ) -> tuple[Tensor, Tensor]:
        routed_out = self.routed(self.shortcut_norm(self.shortcut_read(streams)))
        x = self.attn_norm(self.attn_read(streams))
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
        streams = self.attn_write(streams, attn_out)
        shared_out = self.shared(self.ffn_norm(self.ffn_read(streams)))
        streams = self.ffn_write(streams, add(routed_out, shared_out))
        k_idx = self.idx_k_norm(self.idx_wk(x))
        kv_kidx = concat((k_raw, v_raw, k_idx), dim=2)
        return streams, kv_kidx


class FusedDSASparsePreBlock(nn.Model):
    """1M-context sparse DSA Part A (shares exact weights with FusedDSAFlashMoEBlock)."""

    def __init__(self, seq: int = 1):
        self.seq = seq
        self.attn_read = WideReadMod()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.idx_q_norm = nn.LayerNorm(DIM, eps=DSA_IDX_EPS)
        self.idx_wq_b = nn.Linear(DIM, DSA_IDX_HEADS * DSA_IDX_DIM, bits=8, bias=False)
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.idx_weights = nn.Linear(DIM, DSA_IDX_HEADS, bits=8, bias=False)
        self.shortcut_read = WideReadMod()
        self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.routed = FusedRoutedMoE()

    def forward(self, streams: Tensor) -> tuple[Tensor, Tensor, Tensor, Tensor, Tensor]:
        routed_out = self.routed(self.shortcut_norm(self.shortcut_read(streams)))
        x = self.attn_norm(self.attn_read(streams))
        qkv = self.wqkv(x)
        q = Slice(2, 0, N_HEADS * HEAD_DIM)(qkv)
        k = Slice(2, N_HEADS * HEAD_DIM, (N_HEADS + 1) * HEAD_DIM)(qkv)
        v = Slice(2, (N_HEADS + 1) * HEAD_DIM, DSA_QKV_WIDTH)(qkv)
        k_idx = self.idx_k_norm(self.idx_wk(x))
        kv_kidx = concat((k, v, k_idx), dim=2)
        q_idx = self.idx_wq_b(self.idx_q_norm(x))
        w_idx = mul(self.idx_weights(x), DSA_IDX_WEIGHT_SCALE)
        return routed_out, q, kv_kidx, q_idx, w_idx


class FusedDSASparsePostBlock(nn.Model):
    """1M-context sparse DSA Part B over top-2048 selected KV rows (shares weights with Flash block)."""

    def __init__(self, seq: int = 1):
        self.seq = seq
        self.qk = GroupMatMul(N_HEADS)
        self.pv = GroupMatMul(N_HEADS)
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteMod(seq)
        self.ffn_read = WideReadMod()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)
        self.ffn_write = WideWriteMod(seq)

    def forward(
        self, streams: Tensor, routed_out: Tensor, q: Tensor, ks: Tensor, vs: Tensor, mask: Tensor
    ) -> Tensor:
        qh = transpose(reshape(q, (1, self.seq, N_HEADS, HEAD_DIM)), (0, 2, 1, 3))
        probs = softmax(add(mul(self.qk(qh, transpose(ks, (0, 1, 3, 2))), HEAD_DIM**-0.5), mask), dim=-1)
        ctx = transpose(self.pv(probs, vs), (0, 2, 1, 3))
        streams = self.attn_write(streams, self.wo(reshape(ctx, (1, self.seq, N_HEADS * HEAD_DIM))))
        shared_out = self.shared(self.ffn_norm(self.ffn_read(streams)))
        return self.ffn_write(streams, add(routed_out, shared_out))


# --- Tail CPU-overlapped Shortcut-MoE stages (blocks 36 & 37 + 38, 39 + head) ---

class CPUMoERouterStub(nn.Model):
    """Computes shortcut_read -> shortcut_norm -> gate_down -> (scores [512], latent [768]) for CPU MXFP4 MoE."""

    def __init__(self):
        self.shortcut_read = WideReadMod()
        self.shortcut_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.gate_down = nn.Linear(DIM, MOE_EXPERTS + MOE_LATENT, bits=8, bias=False)

    def forward(self, streams: Tensor) -> tuple[Tensor, Tensor]:
        gd = self.gate_down(self.shortcut_norm(self.shortcut_read(streams)))
        return sigmoid(Slice(2, 0, MOE_EXPERTS)(gd)), Slice(2, MOE_EXPERTS, MOE_EXPERTS + MOE_LATENT)(gd)


class B36FlashBodyModel(nn.Model):
    """Block 36 DSA (on-NPU FlashAttention) + shared expert (runs on NPU || CPU b36 MXFP4 MoE!)."""

    def __init__(self, seq: int):
        self.seq = seq
        self.attn_read = WideReadMod()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.cache = nn.KVCache(axis=2, need_align=True, write_back=True)
        self.attention = FlashAttention(
            num_heads=N_HEADS, num_kv_heads=1, is_causal=True,
            q_bits=8, k_bits=8, v_bits=8, p_bits=8,
        )
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteMod(seq)
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.ffn_read = WideReadMod()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)

    def forward(
        self, streams: Tensor, valid: Tensor, current: Tensor, ports: CachePorts[Tensor]
    ) -> tuple[Tensor, Tensor, Tensor]:
        x = self.attn_norm(self.attn_read(streams))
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
        streams = self.attn_write(streams, self.wo(reshape(transpose(ctx, (0, 2, 1, 3)), (1, self.seq, N_HEADS * HEAD_DIM))))
        shared_out = self.shared(self.ffn_norm(self.ffn_read(streams)))
        k_idx = self.idx_k_norm(self.idx_wk(x))
        return streams, shared_out, concat((k_raw, v_raw, k_idx), dim=2)


class B36SparsePreModel(nn.Model):
    """1M-context sparse DSA Part A for block 36 (no NPU MoE; CPU runs b36 MXFP4 MoE in parallel)."""

    def __init__(self):
        self.attn_read = WideReadMod()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.wqkv = nn.Linear(DIM, DSA_QKV_WIDTH, bits=8, bias=False)
        self.idx_q_norm = nn.LayerNorm(DIM, eps=DSA_IDX_EPS)
        self.idx_wq_b = nn.Linear(DIM, DSA_IDX_HEADS * DSA_IDX_DIM, bits=8, bias=False)
        self.idx_wk = nn.Linear(DIM, DSA_IDX_DIM, bits=8, bias=False)
        self.idx_k_norm = nn.LayerNorm(DSA_IDX_DIM, eps=DSA_IDX_EPS)
        self.idx_weights = nn.Linear(DIM, DSA_IDX_HEADS, bits=8, bias=False)

    def forward(self, streams: Tensor) -> tuple[Tensor, Tensor, Tensor, Tensor]:
        x = self.attn_norm(self.attn_read(streams))
        qkv = self.wqkv(x)
        q = Slice(2, 0, N_HEADS * HEAD_DIM)(qkv)
        k = Slice(2, N_HEADS * HEAD_DIM, (N_HEADS + 1) * HEAD_DIM)(qkv)
        v = Slice(2, (N_HEADS + 1) * HEAD_DIM, DSA_QKV_WIDTH)(qkv)
        k_idx = self.idx_k_norm(self.idx_wk(x))
        return q, concat((k, v, k_idx), dim=2), self.idx_wq_b(self.idx_q_norm(x)), mul(self.idx_weights(x), DSA_IDX_WEIGHT_SCALE)


class B36SparsePostModel(nn.Model):
    """1M-context sparse DSA Part B for block 36 -> streams_mid36, shared_36."""

    def __init__(self):
        self.qk = GroupMatMul(N_HEADS)
        self.pv = GroupMatMul(N_HEADS)
        self.wo = nn.Linear(N_HEADS * HEAD_DIM, DIM, bits=8, bias=False)
        self.attn_write = WideWriteMod(1)
        self.ffn_read = WideReadMod()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)

    def forward(self, streams: Tensor, q: Tensor, ks: Tensor, vs: Tensor, mask: Tensor) -> tuple[Tensor, Tensor]:
        qh = transpose(reshape(q, (1, 1, N_HEADS, HEAD_DIM)), (0, 2, 1, 3))
        probs = softmax(add(mul(self.qk(qh, transpose(ks, (0, 1, 3, 2))), HEAD_DIM**-0.5), mask), dim=-1)
        ctx = transpose(self.pv(probs, vs), (0, 2, 1, 3))
        streams = self.attn_write(streams, self.wo(reshape(ctx, (1, 1, N_HEADS * HEAD_DIM))))
        return streams, self.shared(self.ffn_norm(self.ffn_read(streams)))


class CPUMoEFinishStage(nn.Model):
    """Finishes a CPU-MoE block: expert_norm -> up -> + shared -> ffn_write."""

    def __init__(self, seq: int):
        self.expert_norm = nn.RMSNorm(MOE_LATENT, eps=NORM_EPS)
        self.up = nn.Linear(MOE_LATENT, DIM, bits=8, bias=False)
        self.ffn_write = WideWriteMod(seq)

    def forward(self, streams: Tensor, shared_out: Tensor, routed_latent: Tensor) -> Tensor:
        routed_out = self.up(self.expert_norm(routed_latent))
        return self.ffn_write(streams, add(routed_out, shared_out))


class B37BodyModel(nn.Model):
    """Block 37 GDP + shared expert (runs on NPU || CPU b37 MXFP4 MoE!)."""

    def __init__(self, seq: int):
        self.seq = seq
        self.attn_read = WideReadMod()
        self.attn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.gdp = FusedGDPSublayer(seq, bits=4)
        self.attn_write = WideWriteMod(seq)
        self.ffn_read = WideReadMod()
        self.ffn_norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.shared = DenseFFNSublayer(MOE_HIDDEN, bits=4)

    def forward(self, streams: Tensor, qkv_hist: Tensor, state: Tensor) -> tuple[Tensor, Tensor, Tensor, Tensor]:
        gdp_out, hist_out, st_out, snaps = self.gdp(self.attn_norm(self.attn_read(streams)), qkv_hist, state)
        streams = self.attn_write(streams, gdp_out)
        shared_out = self.shared(self.ffn_norm(self.ffn_read(streams)))
        return streams, shared_out, hist_out, (snaps if self.seq > 1 else st_out)


class TapReadoutStage(nn.Model):
    """Wide-residual readout for DFlash2 block_readout taps (3 floats)."""

    def __init__(self):
        self.readout = WideReadMod()

    def forward(self, streams: Tensor) -> Tensor:
        return self.readout(streams)


class ReadoutHeadModel(nn.Model):
    def __init__(self, seq: int, bits: int = 4):
        self.readout = WideReadMod()
        self.norm = nn.RMSNorm(DIM, eps=NORM_EPS)
        self.lm_head = nn.Linear(DIM, VOCAB_SIZE, bits=bits, bias=False)

    def forward(self, streams: Tensor) -> tuple[Tensor, Tensor, Tensor]:
        tap = self.readout(streams)
        h = self.norm(tap)
        return argmax(self.lm_head(h), dim=-1), h, tap


class DraftHeadModel(nn.Model):
    def __init__(self, seq: int, bits: int = 4):
        self.lm_head = nn.Linear(DIM, VOCAB_SIZE, bits=bits, bias=False)

    def forward(self, hidden: Tensor) -> Tensor:
        return argmax(self.lm_head(hidden), dim=-1)


# --- DFlash2 (TensorFold/NemoChonk-Nano-95B-A7B-DFlash2) ---

class DFlash2FCModel(nn.Model):
    def __init__(self, seq: int):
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
        mlp_out = self.down_proj(mul(silu(self.gate_proj(ymc)), self.up_proj(ymc)))
        return add(x, self.mlp_conv.apply_taps(mlp_out, pm, 1))


class DFlash2BodyModel(nn.Model):
    def __init__(self):
        self.layers = nn.ModuleList([DFlash2Layer(use_rope=(i not in DFLASH_NO_ROPE_LAYERS)) for i in range(DFLASH_LAYERS)])
        self.norm = nn.RMSNorm(DIM, eps=DFLASH_EPS)

    def forward(self, x: Tensor, context: Tensor, cos: Tensor, sin: Tensor, mask: Tensor) -> Tensor:
        for layer in self.layers:
            x = layer(x, context, cos, sin, mask)
        return self.norm(Slice(1, 1, VERIFY_WIDTH)(x))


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
        """Keep exact native packed OCP MXFP4 tensors for ARMv9 NEON CPU Shortcut-MoE."""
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

    out[f"{prefix}.attn_read.read_logit"] = f16(f"{p}.attention_connection.reader.read_logit")
    out[f"{prefix}.attn_write.write_logit"] = f16(f"{p}.attention_connection.writer.write_logit")
    out[f"{prefix}.attn_write.retention_logit"] = f16(f"{p}.attention_connection.writer.discount.retention_logit")
    out[f"{prefix}.attn_norm.weight"] = f16(f"{p}.attention_norm.weight")

    if spec.mixer_type == "gdp":
        out[f"{prefix}.gdp.wqkv_gate.weight"] = torch.cat([
            f16(f"{p}.attention.wq.weight"),
            f16(f"{p}.attention.wk.weight"),
            f16(f"{p}.attention.wv.weight"),
            f16(f"{p}.attention.wo_gate.weight"),
        ], dim=0).contiguous()
        out[f"{prefix}.gdp.w_decay_beta.weight"] = torch.cat([
            f16(f"{p}.attention.w_decay.weight"),
            f16(f"{p}.attention.w_beta.weight"),
        ], dim=0).contiguous()
        out[f"{prefix}.gdp.wo.weight"] = f16(f"{p}.attention.wo.weight")
        out[f"{prefix}.gdp.qkv_conv"] = torch.cat([
            f16(f"{p}.attention.q_conv1d.weight"),
            f16(f"{p}.attention.k_conv1d.weight"),
            f16(f"{p}.attention.v_conv1d.weight"),
        ], dim=0).contiguous()
        out[f"{prefix}.gdp.A_log"] = f16(f"{p}.attention.decay.A_log")
        out[f"{prefix}.gdp.dt_bias"] = f16(f"{p}.attention.decay.dt_bias")
        out[f"{prefix}.gdp.o_norm_w"] = f16(f"{p}.attention.o_norm.weight").view(GDP_HEADS, GDP_V_DIM).contiguous()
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
        out[f"{prefix}.ffn_read.read_logit"] = f16(f"{fp}.ffn_connection.reader.read_logit")
        out[f"{prefix}.ffn_write.write_logit"] = f16(f"{fp}.ffn_connection.writer.write_logit")
        out[f"{prefix}.ffn_write.retention_logit"] = f16(f"{fp}.ffn_connection.writer.discount.retention_logit")
        out[f"{prefix}.ffn_norm.weight"] = f16(f"{fp}.ffn_norm.weight")
        out[f"{prefix}.ffn.w1.weight"] = f16(f"{fp}.ffn.ffn.w1.weight")
        out[f"{prefix}.ffn.w2.weight"] = f16(f"{fp}.ffn.ffn.w2.weight")
    elif spec.ffn_type == "moe":
        out[f"{prefix}.ffn_read.read_logit"] = f16(f"{p}.ffn_connection.reader.read_logit")
        out[f"{prefix}.ffn_write.write_logit"] = f16(f"{p}.ffn_connection.writer.write_logit")
        out[f"{prefix}.ffn_write.retention_logit"] = f16(f"{p}.ffn_connection.writer.discount.retention_logit")
        out[f"{prefix}.ffn_norm.weight"] = f16(f"{p}.ffn_norm.weight")
        out[f"{prefix}.shared.w1.weight"] = f16(f"{p}.shared_experts.w1.weight")
        out[f"{prefix}.shared.w2.weight"] = f16(f"{p}.shared_experts.w2.weight")
        gate_down = torch.cat([f16(f"{p}.gate.weight"), f16(f"{p}.routed_expert_down_proj.weight")], dim=0).contiguous()
        if include_npu_moe:
            out[f"{prefix}.shortcut_read.read_logit"] = f16(f"{p}.shortcut_moe_reader.read_logit")
            out[f"{prefix}.shortcut_norm.weight"] = f16(f"{p}.shortcut_moe_pre_norm.weight")
            out[f"{prefix}.routed.gate_down.weight"] = gate_down
            out[f"{prefix}.routed.router_biases"] = f16(f"{p}.router_biases")
            out[f"{prefix}.routed.expert_norm.weight"] = f16(f"{p}.routed_expert_norm.weight")
            out[f"{prefix}.routed.up.weight"] = f16(f"{p}.routed_expert_up_proj.weight")
            w1, w2 = reader.stack_mxfp4_experts(p)
            out[f"{prefix}.routed.moe.up.weight"] = w1
            out[f"{prefix}.routed.moe.down.weight"] = w2
        else:
            # Separate route + finish keys for CPU-overlapped Shortcut-MoE
            out[f"{prefix}_route.shortcut_read.read_logit"] = f16(f"{p}.shortcut_moe_reader.read_logit")
            out[f"{prefix}_route.shortcut_norm.weight"] = f16(f"{p}.shortcut_moe_pre_norm.weight")
            out[f"{prefix}_route.gate_down.weight"] = gate_down
            out[f"{prefix}_fin.expert_norm.weight"] = f16(f"{p}.routed_expert_norm.weight")
            out[f"{prefix}_fin.up.weight"] = f16(f"{p}.routed_expert_up_proj.weight")
            out[f"{prefix}_fin.ffn_write.write_logit"] = f16(f"{p}.ffn_connection.writer.write_logit")
            out[f"{prefix}_fin.ffn_write.retention_logit"] = f16(f"{p}.ffn_connection.writer.discount.retention_logit")

    return out


class Mistral5Pipe(CraftExportPipeline):
    def __init__(self, spec_fn, *, model_dir: Path, model_name: str):
        self._spec_fn = spec_fn
        super().__init__(model_dir=model_dir, model_name=model_name)

    def build_graphs(self):
        return self._spec_fn()


def _build_segment_specs(
    seg_name: str,
    block_indices: list[int],
    all_specs: list[BlockSpec],
    *,
    append_b36_route: bool,
    with_sparse: bool,
    jobs: int,
) -> list[CraftGraphSpec]:
    """Build monolithic FlashAttention graphs (T=1 & T=8) + shared-weight 1M-ctx sparse graphs."""
    specs_out: list[CraftGraphSpec] = []
    seg_blocks = [all_specs[i] for i in block_indices]

    # 1. Monolithic fast-path graphs (pos <= 2048): T=1 (plain max-speed decode) + T=8 (prefill / DFlash2 verify)
    for seq in (1, VERIFY_WIDTH):
        bd = nn.ModelBindings()
        in_specs: dict[str, tir.TensorSpec] = {
            "streams": tir.TensorSpec((1, seq, NUM_RESIDUALS, DIM)),
            "valid": tir.TensorSpec((1,), "int32"),
            "current": tir.TensorSpec((1,), "int32"),
        }
        for s in seg_blocks:
            if s.mixer_type == "gdp":
                in_specs[f"h{s.block_idx}"] = tir.TensorSpec((1, QKV_WIDTH, 3))
                in_specs[f"s{s.block_idx}"] = tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM))
        gb = tir.GraphBuilder(in_specs)
        streams = gb.input("streams")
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
                streams, ho, so = gb.call(st, streams, gb.input(f"h{s.block_idx}"), gb.input(f"s{s.block_idx}"), outputs=3)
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
                streams, kv_kidx = gb.call(st, streams, valid, current, outputs=2)
                outs[f"kv{s.block_idx}"] = kv_kidx

            if s.block_idx in DFLASH_TAPS:
                tap_st = bd.bind_model(TapReadoutStage(), prefix="tap_ro", logical_prefix=f"tap_ro_t{seq}")
                outs[f"tap_{s.block_idx}"] = gb.call(tap_st, streams, outputs=1)

        if append_b36_route:
            rt_st = bd.bind_model(CPUMoERouterStub(), prefix="layers.36_route", logical_prefix=f"cpu_moe_route_t{seq}")
            sc36, lat36 = gb.call(rt_st, streams, outputs=2)
            outs["scores_36"] = sc36
            outs["latent_36"] = lat36

        outs["streams"] = streams
        specs_out.append(
            CraftGraphSpec(
                component=seg_name,
                bucket=seq,
                name=f"{seg_name}_t{seq}",
                weight_group=seg_name,
                program=gb.build(outs),
                registry=bd.finish(),
                compile_options=_llm_opts(len(seg_blocks), jobs, flash_attention=2),
            )
        )

    # 2. Shared-weight 1M-context sparse-DSA graphs (pos > 2048, T=1), split only at DSA blocks
    if with_sparse:
        # Split seg_blocks into chunks around DSA blocks:
        #   chunk 0: [GDP... , DSA_pre]
        #   chunk k: [DSA_post, GDP..., DSA_pre]
        #   last:    [DSA_post, GDP..., (b36_route?)]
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
            in_specs = {"streams": tir.TensorSpec((1, 1, NUM_RESIDUALS, DIM))}
            if prev_dsa is not None:
                in_specs["routed_out"] = tir.TensorSpec((1, 1, DIM))
                in_specs["q"] = tir.TensorSpec((1, 1, N_HEADS * HEAD_DIM))
                in_specs["ks"] = tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM))
                in_specs["vs"] = tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM))
                in_specs["mask"] = tir.TensorSpec((1, 1, 1, DSA_TOPK))
            for g in mid_gdps:
                in_specs[f"h{g.block_idx}"] = tir.TensorSpec((1, QKV_WIDTH, 3))
                in_specs[f"s{g.block_idx}"] = tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM))

            gb = tir.GraphBuilder(in_specs)
            streams = gb.input("streams")
            outs = {}
            if prev_dsa is not None:
                post_st = bd.bind_model(
                    FusedDSASparsePostBlock(1),
                    prefix="layers",
                    logical_prefix="dsa_sp_post_t1",
                    indices=(prev_dsa.block_idx,),
                )
                streams = gb.call(
                    post_st, streams, gb.input("routed_out"), gb.input("q"),
                    gb.input("ks"), gb.input("vs"), gb.input("mask"), outputs=1,
                )
            for g in mid_gdps:
                gst = bd.bind_model(
                    FusedGDPBlock(1, g.ffn_type),
                    prefix="layers",
                    logical_prefix=f"gdp_{g.ffn_type}_t1",
                    indices=(g.block_idx,),
                )
                streams, ho, so = gb.call(gst, streams, gb.input(f"h{g.block_idx}"), gb.input(f"s{g.block_idx}"), outputs=3)
                outs[f"h{g.block_idx}"] = ho
                outs[f"s{g.block_idx}"] = so
                if g.block_idx in DFLASH_TAPS:
                    tap_st = bd.bind_model(TapReadoutStage(), prefix="tap_ro", logical_prefix="tap_ro_t1")
                    outs[f"tap_{g.block_idx}"] = gb.call(tap_st, streams, outputs=1)

            if end_dsa is not None:
                pre_st = bd.bind_model(
                    FusedDSASparsePreBlock(1),
                    prefix="layers",
                    logical_prefix="dsa_sp_pre_t1",
                    indices=(end_dsa.block_idx,),
                )
                r_out, q_out, kvk, qi, wi = gb.call(pre_st, streams, outputs=5)
                outs["routed_out"] = r_out
                outs["q"] = q_out
                outs["kv_kidx"] = kvk
                outs["q_idx"] = qi
                outs["w_idx"] = wi
            elif append_b36_route:
                rt_st = bd.bind_model(CPUMoERouterStub(), prefix="layers.36_route", logical_prefix="cpu_moe_route_t1")
                sc36, lat36 = gb.call(rt_st, streams, outputs=2)
                outs["scores_36"] = sc36
                outs["latent_36"] = lat36

            outs["streams"] = streams
            specs_out.append(
                CraftGraphSpec(
                    component=seg_name,
                    bucket=bucket_id,
                    name=f"{seg_name}_sp{sub_idx}_t1",
                    weight_group=seg_name,
                    program=gb.build(outs),
                    registry=bd.finish(),
                    compile_options=_llm_opts(20, jobs, flash_attention=2),
                )
            )
            sub_idx += 1
            bucket_id += 1
            prev_dsa = end_dsa
            cursor = dpos + 1

    return specs_out


def _build_tail_specs(head_bits: int, *, with_sparse: bool, jobs: int) -> list[CraftGraphSpec]:
    """Build seg_tail graphs (b36_body, b36_fin_b37_route, b37_body, tail_head, draft_head + sparse b36)."""
    specs: list[CraftGraphSpec] = []
    bucket = 1

    for seq in (1, VERIFY_WIDTH):
        # 1. b36_body (on-NPU FlashAttention DSA + shared, runs || CPU b36 MXFP4 MoE)
        bd = nn.ModelBindings()
        kv_p = kv_cache_ports((1, 1, DSA_TOPK, HEAD_DIM), cache_hmfp=True)
        m36 = bd.bind_model(B36FlashBodyModel(seq), prefix="layers.36", layer_ports=kv_p)
        gb = tir.GraphBuilder({
            "streams": tir.TensorSpec((1, seq, NUM_RESIDUALS, DIM)),
            "valid": tir.TensorSpec((1,), "int32"),
            "current": tir.TensorSpec((1,), "int32"),
        })
        st_m, sh_m, kv_m = gb.call(m36, *gb.inputs, outputs=3)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"b36_body_t{seq}", "seg_tail",
            gb.build({"streams": st_m, "shared": sh_m, "kv36": kv_m}),
            bd.finish(), _llm_opts(2, jobs, flash_attention=2),
        ))
        bucket += 1

        # 2. b36_fin_b37_route (finishes b36 with CPU routed_36 + computes b37 router stub)
        bd = nn.ModelBindings()
        fin36 = bd.bind_model(CPUMoEFinishStage(seq), prefix="layers.36_fin")
        rt37 = bd.bind_model(CPUMoERouterStub(), prefix="layers.37_route")
        gb = tir.GraphBuilder({
            "streams": tir.TensorSpec((1, seq, NUM_RESIDUALS, DIM)),
            "shared": tir.TensorSpec((1, seq, DIM)),
            "routed_latent": tir.TensorSpec((1, seq, MOE_LATENT)),
        })
        s36 = gb.call(fin36, gb.input("streams"), gb.input("shared"), gb.input("routed_latent"), outputs=1)
        sc37, lat37 = gb.call(rt37, s36, outputs=2)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"b36_fin_b37_route_t{seq}", "seg_tail",
            gb.build({"streams": s36, "scores_37": sc37, "latent_37": lat37}),
            bd.finish(), _llm_opts(20, jobs, flash_attention=2),
        ))
        bucket += 1

        # 3. b37_body (b37 GDP + shared, runs || CPU b37 MXFP4 MoE)
        bd = nn.ModelBindings()
        m37 = bd.bind_model(B37BodyModel(seq), prefix="layers.37")
        gb = tir.GraphBuilder({
            "streams": tir.TensorSpec((1, seq, NUM_RESIDUALS, DIM)),
            "h37": tir.TensorSpec((1, QKV_WIDTH, 3)),
            "s37": tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)),
        })
        st37, sh37, h37o, s37o = gb.call(m37, *gb.inputs, outputs=4)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"b37_body_t{seq}", "seg_tail",
            gb.build({"streams": st37, "shared": sh37, "h37": h37o, "s37": s37o}),
            bd.finish(), _llm_opts(20, jobs, flash_attention=2),
        ))
        bucket += 1

        # 4. tail_head (b37 finish -> b38 GDP+Dense -> b39 GDP+Dense -> lm_head + argmax + tap_39!)
        bd = nn.ModelBindings()
        fin37 = bd.bind_model(CPUMoEFinishStage(seq), prefix="layers.37_fin")
        b38 = bd.bind_model(FusedGDPBlock(seq, "dense"), prefix="layers", logical_prefix=f"gdp_dense_t{seq}", indices=(38,))
        b39 = bd.bind_model(FusedGDPBlock(seq, "dense"), prefix="layers", logical_prefix=f"gdp_dense_t{seq}", indices=(39,))
        hd = bd.bind_model(ReadoutHeadModel(seq, bits=head_bits), prefix="h")
        gb = tir.GraphBuilder({
            "streams": tir.TensorSpec((1, seq, NUM_RESIDUALS, DIM)),
            "shared": tir.TensorSpec((1, seq, DIM)),
            "routed_latent": tir.TensorSpec((1, seq, MOE_LATENT)),
            "h38": tir.TensorSpec((1, QKV_WIDTH, 3)),
            "s38": tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)),
            "h39": tir.TensorSpec((1, QKV_WIDTH, 3)),
            "s39": tir.TensorSpec((1, GDP_HEADS, GDP_K_DIM, GDP_V_DIM)),
        })
        s = gb.call(fin37, gb.input("streams"), gb.input("shared"), gb.input("routed_latent"), outputs=1)
        s, h38o, s38o = gb.call(b38, s, gb.input("h38"), gb.input("s38"), outputs=3)
        s, h39o, s39o = gb.call(b39, s, gb.input("h39"), gb.input("s39"), outputs=3)
        toks, hid, tap39 = gb.call(hd, s, outputs=3)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"tail_head_t{seq}", "seg_tail",
            gb.build({"tokens": toks, "hidden": hid, "tap_39": tap39, "h38": h38o, "s38": s38o, "h39": h39o, "s39": s39o}),
            bd.finish(), _llm_opts(20, jobs, flash_attention=2),
        ))
        bucket += 1

    # 5. Draft head buckets sharing lm_head weights inside seg_tail/weights.bin
    for seq in (1, VERIFY_WIDTH - 1):
        bd = nn.ModelBindings()
        dh = bd.bind_model(DraftHeadModel(seq, bits=head_bits), prefix="h")
        gb = tir.GraphBuilder({"hidden": tir.TensorSpec((1, seq, DIM))})
        res = gb.call(dh, *gb.inputs, outputs=1)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, f"draft_head_t{seq}", "seg_tail",
            gb.build({"tokens": res}), bd.finish(), _llm_opts(20, jobs, flash_attention=2),
        ))
        bucket += 1

    # 6. Optional 1M-ctx sparse DSA pre/post for block 36 (shares exact b36 weights!)
    if with_sparse:
        bd = nn.ModelBindings()
        pre = bd.bind_model(B36SparsePreModel(), prefix="layers.36")
        gb = tir.GraphBuilder({"streams": tir.TensorSpec((1, 1, NUM_RESIDUALS, DIM))})
        q, kvk, qi, wi = gb.call(pre, *gb.inputs, outputs=4)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, "b36_sp_pre_t1", "seg_tail",
            gb.build({"q": q, "kv_kidx": kvk, "q_idx": qi, "w_idx": wi}),
            bd.finish(), _llm_opts(20, jobs, flash_attention=2),
        ))
        bucket += 1

        bd = nn.ModelBindings()
        post = bd.bind_model(B36SparsePostModel(), prefix="layers.36")
        gb = tir.GraphBuilder({
            "streams": tir.TensorSpec((1, 1, NUM_RESIDUALS, DIM)),
            "q": tir.TensorSpec((1, 1, N_HEADS * HEAD_DIM)),
            "ks": tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM)),
            "vs": tir.TensorSpec((1, 1, DSA_TOPK, HEAD_DIM)),
            "mask": tir.TensorSpec((1, 1, 1, DSA_TOPK)),
        })
        st_m, sh_m = gb.call(post, *gb.inputs, outputs=2)
        specs.append(CraftGraphSpec(
            "seg_tail", bucket, "b36_sp_post_t1", "seg_tail",
            gb.build({"streams": st_m, "shared": sh_m}),
            bd.finish(), _llm_opts(20, jobs, flash_attention=2),
        ))

    return specs


def _build_dflash2_fc_specs(jobs: int) -> list[CraftGraphSpec]:
    specs = []
    for seq in (1, VERIFY_WIDTH):
        bd = nn.ModelBindings()
        m = bd.bind_model(DFlash2FCModel(seq), prefix="df")
        gb = tir.GraphBuilder({"taps": tir.TensorSpec((1, seq, 5 * DIM))})
        res = gb.call(m, *gb.inputs, outputs=1)
        specs.append(CraftGraphSpec(
            "dflash2_fc", seq, f"dflash2_fc_t{seq}", "dflash2_fc",
            gb.build({"features": res}), bd.finish(), _llm_opts(2, jobs),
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
    res = gb.call(m, *gb.inputs, outputs=1)
    return [CraftGraphSpec(
        "dflash2_body", DFLASH_BLOCK, "dflash2_body", "dflash2_body",
        gb.build({"hidden": res}), bd.finish(), _llm_opts(DFLASH_LAYERS, jobs),
    )]


def _export_component(
    name: str, tensors: dict[str, torch.Tensor], spec_fn, output_dir: Path, cache_dir: Path, *, pack_jobs: int = 2
):
    out = output_dir / name
    if (out / "weights.bin.json").is_file():
        print(f"[skip] {name} already exported", flush=True)
        return
    t0 = time.time()
    with TemporaryDirectory(prefix=f"m5v2_{name}_") as tmp:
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
    with TemporaryDirectory(prefix=f"m5v2_{name}_") as tmp:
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

    body_tensors: dict[str, torch.Tensor] = {"df.norm.weight": raw["norm.weight"].to(torch.float16).contiguous()}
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
            bd.finish(), _llm_opts(2, jobs),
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
            bd.finish(), _llm_opts(2, jobs),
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
    cache = cache_dir or (output.parent / ".mistral5_v2_craft_cache")
    cache.mkdir(parents=True, exist_ok=True)
    reader = ShardReader(source)
    all_specs = build_block_specs()

    # 1. Host BF16 token embeddings + readout_logit + native packed MXFP4 CPU experts (b36, b37)
    if not (output / "tok_embeddings.safetensors").is_file():
        print("[prep] saving host tok_embeddings.safetensors ...", flush=True)
        emb = reader.read_many(["tok_embeddings.weight"])["tok_embeddings.weight"].contiguous()
        save_file({"tok_embeddings.weight": emb}, output / "tok_embeddings.safetensors")

    readout_logit = reader.read_many(["wide_residual_readout.read_logit"])["wide_residual_readout.read_logit"].to(torch.float16).contiguous()
    save_file({"readout_logit": readout_logit}, output / "readout_logit.safetensors")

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

    # 2. Export seg_0 .. seg_3 (26 resident NPU MoE layers + 7 FlashAttention DSA + 29 GDP)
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
                    t["tap_ro.readout.read_logit"] = readout_logit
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
                yield "b36_route.safetensors", {
                    "layers.36_route.shortcut_read.read_logit": f16(f"{p36}.shortcut_moe_reader.read_logit"),
                    "layers.36_route.shortcut_norm.weight": f16(f"{p36}.shortcut_moe_pre_norm.weight"),
                    "layers.36_route.gate_down.weight": torch.cat([
                        f16(f"{p36}.gate.weight"), f16(f"{p36}.routed_expert_down_proj.weight"),
                    ], dim=0).contiguous(),
                }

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

    # 3. Export seg_tail (b36 body/fin, b37 route/body/fin, b38/b39 GDP+Dense, lm_head, draft_head)
    if only_segments is None or "seg_tail" in only_segments:
        if not (output / "seg_tail" / "weights.bin.json").is_file():
            print("[extract] seg_tail (blocks 36..39 + head) ...", flush=True)
            tail_tensors: dict[str, torch.Tensor] = {}
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[36], "layers.36", include_npu_moe=False))
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[37], "layers.37", include_npu_moe=False))
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[38], "layers.38", include_npu_moe=True))
            tail_tensors.update(extract_fused_block_tensors(reader, all_specs[39], "layers.39", include_npu_moe=True))
            hraw = reader.read_many(["wide_residual_readout.read_logit", "norm.weight", "output.weight"])
            tail_tensors["h.readout.read_logit"] = hraw["wide_residual_readout.read_logit"].to(torch.float16).contiguous()
            tail_tensors["h.norm.weight"] = hraw["norm.weight"].to(torch.float16).contiguous()
            tail_tensors["h.lm_head.weight"] = hraw["output.weight"].to(torch.float16).contiguous()
            # Drop unused b36_route keys from seg_tail (b36_route lives in seg_3)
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

    # 4. Write manifest (artifacts.json + config.json) compatible with tiinyos verifyExport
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
        "format_version": 2,
        "context_length": 1048576,
        "verify_width": VERIFY_WIDTH,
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
        "format_version": 2,
        "max_context": 1048576,
        "verify_width": VERIFY_WIDTH,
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
    ap.add_argument("--segments", type=str, default=None, help="Comma-separated segments (e.g. seg_3,seg_tail)")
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
