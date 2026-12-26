"""PyTorch ground-truth reference for Mistral 5 Nano blocks, DFlash2, and MTP.

Used to verify numerical parity of every compiled Houmo NPU graph against the
official vLLM Mistral Large 5 math before full 40-block export.
"""

from __future__ import annotations

import math
from pathlib import Path

import torch
import torch.nn.functional as F

from .spec import (
    CLAMP_SCALE,
    DIM,
    DSA_IDX_DIM,
    DSA_IDX_EPS,
    DSA_IDX_HEADS,
    DSA_IDX_WEIGHT_SCALE,
    DSA_TOPK,
    GDP_HEADS,
    GDP_HOUSEHOLDER,
    GDP_K_DIM,
    GDP_V_DIM,
    HEAD_DIM,
    MOE_ROUTED_SCALE,
    MOE_TOPK,
    N_HEADS,
    NORM_EPS,
    NUM_RESIDUALS,
    WIDE_MAX_FORGET,
    unpack_mxfp4,
)


def rms_norm(x: torch.Tensor, weight: torch.Tensor, eps: float = NORM_EPS) -> torch.Tensor:
    xf = x.float()
    return (xf * torch.rsqrt(xf.pow(2).mean(dim=-1, keepdim=True) + eps) * weight.float()).to(x.dtype)


def clamped_relu2(x: torch.Tensor, scale: float = CLAMP_SCALE) -> torch.Tensor:
    c = (scale * torch.tanh(x.float() / scale)).to(x.dtype)
    return F.relu(c).square()


def wide_read(streams: torch.Tensor, read_logit: torch.Tensor) -> torch.Tensor:
    # streams: [B, T, 3, D], read_logit: [3]
    factors = torch.sigmoid(read_logit.float()).view(1, 1, NUM_RESIDUALS, 1)
    return (streams.float() * factors).sum(dim=2).to(streams.dtype)


def wide_write(
    streams: torch.Tensor,
    update: torch.Tensor,
    write_logit: torch.Tensor,
    retention_logit: torch.Tensor,
) -> torch.Tensor:
    # Y_k = (1 - 0.1 * sigmoid(-r_k)) * X_k + 2 * sigmoid(w_k) * U
    write = (2.0 * torch.sigmoid(write_logit.float())).view(1, 1, NUM_RESIDUALS, 1)
    ret = (1.0 - WIDE_MAX_FORGET * torch.sigmoid(-retention_logit.float())).view(1, 1, NUM_RESIDUALS, 1)
    return (streams.float() * ret + update.float().unsqueeze(2) * write).to(streams.dtype)


def ref_gdp_step(
    x: torch.Tensor,
    weights: dict[str, torch.Tensor],
    q_hist: torch.Tensor,
    k_hist: torch.Tensor,
    v_hist: torch.Tensor,
    state: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Exact single-token or multi-token GDP reference (num_householder=3, norm_before_gate=False)."""
    B, T, _ = x.shape
    xf = x.float()

    def conv4(proj_w: torch.Tensor, conv_w: torch.Tensor, hist: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        raw = F.linear(xf, proj_w.float())  # [B, T, C]
        win = torch.cat((hist.float(), raw.transpose(1, 2)), dim=2)  # [B, C, 3+T]
        out = F.conv1d(win, conv_w.float().unsqueeze(1), groups=conv_w.shape[0])  # [B, C, T]
        return F.silu(out).transpose(1, 2), win[:, :, -3:].to(hist.dtype)

    q, q_hist_new = conv4(weights["wq.weight"], weights["q_conv1d.weight"], q_hist)
    k, k_hist_new = conv4(weights["wk.weight"], weights["k_conv1d.weight"], k_hist)
    v, v_hist_new = conv4(weights["wv.weight"], weights["v_conv1d.weight"], v_hist)
    gate = F.linear(xf, weights["wo_gate.weight"].float())  # [B, T, 1536]
    decay_logit = F.linear(xf, weights["w_decay.weight"].float())  # [B, T, 24]
    beta_logit = F.linear(xf, weights["w_beta.weight"].float())  # [B, T, 72]

    q = F.normalize(q.view(B, T, GDP_HEADS, GDP_K_DIM), p=2, dim=-1, eps=1e-6) * (GDP_K_DIM**-0.5)
    k = F.normalize(k.view(B, T, GDP_HEADS, GDP_HOUSEHOLDER, GDP_K_DIM), p=2, dim=-1, eps=1e-6)
    v = v.view(B, T, GDP_HEADS, GDP_HOUSEHOLDER, GDP_V_DIM)
    beta = torch.sigmoid(beta_logit.view(B, T, GDP_HEADS, GDP_HOUSEHOLDER))
    g = -torch.exp(weights["decay.A_log"].float()) * F.softplus(decay_logit + weights["decay.dt_bias"].float())

    s = state.float().clone()  # [B, H, Dk, Dv]
    outs = []
    for t in range(T):
        for h_step in range(GDP_HOUSEHOLDER):
            if h_step == 0:
                s = s * torch.exp(g[:, t, :, None, None])
            kt = k[:, t, :, h_step, :]  # [B, H, Dk]
            vt = v[:, t, :, h_step, :]  # [B, H, Dv]
            bt = beta[:, t, :, h_step, None]  # [B, H, 1]
            pred = torch.einsum("bhk,bhkv->bhv", kt, s)
            delta = bt * (vt - pred)
            s = s + torch.einsum("bhk,bhv->bhkv", kt, delta)
        qt = q[:, t]  # [B, H, Dk]
        outs.append(torch.einsum("bhk,bhkv->bhv", qt, s))

    core = torch.stack(outs, dim=1)  # [B, T, H, Dv]
    gated = core * F.silu(gate.view(B, T, GDP_HEADS, GDP_V_DIM))
    o_w = weights["o_norm.weight"].float().view(1, 1, GDP_HEADS, GDP_V_DIM)
    normed = gated * torch.rsqrt(gated.pow(2).mean(dim=-1, keepdim=True) + NORM_EPS) * o_w
    out = F.linear(normed.reshape(B, T, -1), weights["wo.weight"].float()).to(x.dtype)
    return out, q_hist_new, k_hist_new, v_hist_new, s.to(state.dtype)


def ref_dense_ffn(x: torch.Tensor, w1: torch.Tensor, w2: torch.Tensor) -> torch.Tensor:
    h = clamped_relu2(F.linear(x.float(), w1.float()))
    return F.linear(h, w2.float()).to(x.dtype)


def ref_latent_moe(
    routed_in: torch.Tensor,
    shared_in: torch.Tensor,
    gate_w: torch.Tensor,
    router_biases: torch.Tensor,
    down_w: torch.Tensor,
    up_w: torch.Tensor,
    expert_norm_w: torch.Tensor,
    experts_w1: torch.Tensor,
    experts_w2: torch.Tensor,
    shared_w1: torch.Tensor,
    shared_w2: torch.Tensor,
) -> torch.Tensor:
    """Exact Shortcut Latent MoE reference."""
    logits = F.linear(routed_in.float(), gate_w.float())
    scores = torch.sigmoid(logits)
    keys = scores + router_biases.float()
    topk_ids = torch.topk(keys, k=MOE_TOPK, dim=-1).indices  # [B, T, 10]
    topk_w = scores.gather(-1, topk_ids)
    topk_w = topk_w / topk_w.sum(dim=-1, keepdim=True) * MOE_ROUTED_SCALE

    latent = F.linear(routed_in.float(), down_w.float())  # [B, T, 768]
    B, T, L = latent.shape
    routed = torch.zeros_like(latent)
    for b in range(B):
        for t in range(T):
            acc = torch.zeros(L, dtype=torch.float32)
            for j in range(MOE_TOPK):
                eid = int(topk_ids[b, t, j])
                w = topk_w[b, t, j]
                h = clamped_relu2(F.linear(latent[b, t], experts_w1[eid].float()))
                acc += w * F.linear(h, experts_w2[eid].float())
            routed[b, t] = acc
    routed = rms_norm(routed, expert_norm_w)
    routed_out = F.linear(routed, up_w.float())
    shared_out = ref_dense_ffn(shared_in, shared_w1, shared_w2).float()
    return (routed_out + shared_out).to(routed_in.dtype)


def ref_dsa_attention(
    x: torch.Tensor,
    weights: dict[str, torch.Tensor],
    k_cache: torch.Tensor,
    v_cache: torch.Tensor,
    idx_k_cache: torch.Tensor,
    past_len: int,
) -> tuple[torch.Tensor, int]:
    """Exact NoPE Sparse MQA + DSA Lightning Indexer reference."""
    B, T, _ = x.shape
    xf = x.float()
    q = F.linear(xf, weights["wq.weight"].float()).view(B, T, N_HEADS, HEAD_DIM)
    k = F.linear(xf, weights["wk.weight"].float()).view(B, T, 1, HEAD_DIM)
    v = F.linear(xf, weights["wv.weight"].float()).view(B, T, 1, HEAD_DIM)

    q_in = F.layer_norm(
        xf, (DIM,), weights["indexer.q_input_norm.weight"].float(), weights["indexer.q_input_norm.bias"].float(), DSA_IDX_EPS
    )
    q_idx = F.linear(q_in, weights["indexer.wq_b.weight"].float()).view(B, T, DSA_IDX_HEADS, DSA_IDX_DIM)
    k_idx = F.layer_norm(
        F.linear(xf, weights["indexer.wk.weight"].float()),
        (DSA_IDX_DIM,),
        weights["indexer.k_norm.weight"].float(),
        weights["indexer.k_norm.bias"].float(),
        DSA_IDX_EPS,
    )
    w_idx = F.linear(xf, weights["indexer.weights_proj.weight"].float()) * DSA_IDX_WEIGHT_SCALE  # [B, T, 4]

    k_cache[:, past_len : past_len + T] = k[:, :, 0]
    v_cache[:, past_len : past_len + T] = v[:, :, 0]
    idx_k_cache[:, past_len : past_len + T] = k_idx

    outs = []
    scale = HEAD_DIM**-0.5
    for t in range(T):
        pos = past_len + t + 1
        if pos <= DSA_TOPK:
            ks = k_cache[:, :pos]  # [B, pos, D]
            vs = v_cache[:, :pos]
        else:
            # Lightning indexer: sum_h w_idx[t, h] * relu(q_idx[t, h] @ idx_k_cache[:pos]^T)
            dots = torch.einsum("bhd,bsd->bhs", q_idx[:, t], idx_k_cache[:, :pos].float())
            scores = (F.relu(dots) * w_idx[:, t, :, None]).sum(dim=1)  # [B, pos]
            topk_pos = torch.topk(scores, k=DSA_TOPK, dim=-1).indices  # [B, 2048]
            ks = k_cache.gather(1, topk_pos.unsqueeze(-1).expand(-1, -1, HEAD_DIM))
            vs = v_cache.gather(1, topk_pos.unsqueeze(-1).expand(-1, -1, HEAD_DIM))
        attn_logits = torch.einsum("bhd,bsd->bhs", q[:, t], ks.float()) * scale
        probs = F.softmax(attn_logits, dim=-1)
        out_t = torch.einsum("bhs,bsd->bhd", probs, vs.float())
        outs.append(out_t)
    attn_out = torch.stack(outs, dim=1).reshape(B, T, N_HEADS * HEAD_DIM)
    return F.linear(attn_out, weights["wo.weight"].float()).to(x.dtype), past_len + T
