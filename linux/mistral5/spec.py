"""Mistral 5 Nano (NemoChonk-Nano-95B-A7B) architecture spec, MXFP4 unpacker, and Tekken tokenizer."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path

import torch

PATTERN = "M-M-M*EMEMEM*EMEMEMEM*EMEMEMEM*EMEMEMEM*EMEMEMEM*EMEMEMEM*EMEMEM*EMEM-M-"
DIM = 3072
HEAD_DIM = 256
N_HEADS = 16
N_KV_HEADS = 1
HIDDEN_DIM = 12288
VOCAB_SIZE = 262144
MAX_CONTEXT = 1048576
NORM_EPS = 1e-5
CLAMP_SCALE = 16.0

# Wide residual
NUM_RESIDUALS = 3
WIDE_MAX_FORGET = 0.1

# GDP (Gated Delta Product)
GDP_HEADS = 24
GDP_K_DIM = 128
GDP_V_DIM = 64
GDP_CONV_K = 4
GDP_HOUSEHOLDER = 3
GDP_Q_WIDTH = GDP_HEADS * GDP_K_DIM  # 3072
GDP_K_WIDTH = GDP_HEADS * GDP_HOUSEHOLDER * GDP_K_DIM  # 9216
GDP_V_WIDTH = GDP_HEADS * GDP_HOUSEHOLDER * GDP_V_DIM  # 4608
GDP_OUT_WIDTH = GDP_HEADS * GDP_V_DIM  # 1536

# DSA (DeepSeek Sparse Attention)
DSA_TOPK = 2048
DSA_IDX_HEADS = 4
DSA_IDX_DIM = 128
DSA_IDX_EPS = 1e-6
DSA_IDX_WEIGHT_SCALE = (DSA_IDX_DIM**-0.5) * (DSA_IDX_HEADS**-0.5)

# Latent MoE
MOE_EXPERTS = 512
MOE_TOPK = 10
MOE_LATENT = 768
MOE_HIDDEN = 4096
MOE_ROUTED_SCALE = 3.16

# DFlash2 (TensorFold/NemoChonk-Nano-95B-A7B-DFlash2)
DFLASH_LAYERS = 5
DFLASH_BLOCK = 16
DFLASH_CONV_K = 4
DFLASH_CONV_GROUP = 16
DFLASH_HEADS = 24
DFLASH_KV_HEADS = 8
DFLASH_HEAD_DIM = 128
DFLASH_INTERMEDIATE = 12288
DFLASH_EPS = 1e-6
DFLASH_ROPE_THETA = 10000.0
DFLASH_NO_ROPE_LAYERS = (4,)
DFLASH_TAPS = (0, 10, 19, 29, 39)
DFLASH_MASK_TOKEN = 999
DFLASH_SELECTOR_RANK = 256
DFLASH_SELECTOR_TOPK = 32

FP4_E2M1_LUT = torch.tensor(
    [0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, -0.0, -0.5, -1.0, -1.5, -2.0, -3.0, -4.0, -6.0],
    dtype=torch.float32,
)


@dataclass(frozen=True)
class BlockSpec:
    block_idx: int
    mixer_sublayer: int
    mixer_type: str  # "gdp" | "dsa"
    ffn_sublayer: int | None
    ffn_type: str  # "none" | "dense" | "moe"
    dsa_index: int | None  # 0..7 for DSA blocks
    gdp_index: int | None  # 0..31 for GDP blocks


def build_block_specs(pattern: str = PATTERN) -> list[BlockSpec]:
    """Parse Mistral 5 Nano hybrid_layer_pattern into its 40 fused decoder blocks."""
    specs: list[BlockSpec] = []
    dsa_i = 0
    gdp_i = 0
    sub = 0
    while sub < len(pattern):
        ch = pattern[sub]
        if ch not in ("M", "*"):
            raise ValueError(f"Unexpected mixer symbol {ch!r} at sublayer {sub}")
        mixer_type = "gdp" if ch == "M" else "dsa"
        mixer_sub = sub
        ffn_sub = None
        ffn_type = "none"
        if sub + 1 < len(pattern) and pattern[sub + 1] in ("-", "E"):
            ffn_ch = pattern[sub + 1]
            # In consolidated safetensors, shortcut MoE (`*E` or `ME`) stores both
            # mixer and MoE under mixer_sub, whereas dense FFN (`-`) uses sub + 1.
            if ffn_ch == "E":
                ffn_type = "moe"
                ffn_sub = mixer_sub
            else:
                ffn_type = "dense"
                ffn_sub = sub + 1
            sub += 2
        else:
            sub += 1
        specs.append(
            BlockSpec(
                block_idx=len(specs),
                mixer_sublayer=mixer_sub,
                mixer_type=mixer_type,
                ffn_sublayer=ffn_sub,
                ffn_type=ffn_type,
                dsa_index=dsa_i if mixer_type == "dsa" else None,
                gdp_index=gdp_i if mixer_type == "gdp" else None,
            )
        )
        if mixer_type == "dsa":
            dsa_i += 1
        else:
            gdp_i += 1
    assert len(specs) == 40 and gdp_i == 32 and dsa_i == 8
    return specs


def validate_checkpoint(source: Path) -> dict:
    """Validate Mistral 5 Nano params.json and consolidated safetensors index."""
    params = json.loads((source / "params.json").read_text())
    checks = {
        "dim": DIM,
        "head_dim": HEAD_DIM,
        "hidden_dim": HIDDEN_DIM,
        "n_heads": N_HEADS,
        "n_kv_heads": N_KV_HEADS,
        "vocab_size": VOCAB_SIZE,
        "max_position_embeddings": MAX_CONTEXT,
        "hybrid_layer_pattern": PATTERN,
        "ffn_type": "squared_relu",
        "squared_relu_tanh_clamp_scale": CLAMP_SCALE,
    }
    for key, expected in checks.items():
        if params.get(key) != expected:
            raise ValueError(f"Expected params.json[{key!r}] == {expected!r}, got {params.get(key)!r}")
    if not (source / "consolidated.safetensors.index.json").is_file():
        raise FileNotFoundError(f"Missing consolidated.safetensors.index.json in {source}")
    if not (source / "tekken.json").is_file():
        raise FileNotFoundError(f"Missing tekken.json in {source}")
    return params


def validate_dflash2(dflash_dir: Path) -> dict:
    """Validate TensorFold/NemoChonk-Nano-95B-A7B-DFlash2 checkpoint."""
    cfg = json.loads((dflash_dir / "config.json").read_text())
    if cfg.get("architectures") != ["DFlash2DraftModel"]:
        raise ValueError(f"Expected DFlash2DraftModel, got {cfg.get('architectures')}")
    dc = cfg.get("dflash_config", {})
    expected = {
        "block_size": DFLASH_BLOCK,
        "conv_kernel_size": DFLASH_CONV_K,
        "conv_group_size": DFLASH_CONV_GROUP,
        "mask_token_id": DFLASH_MASK_TOKEN,
        "target_layer_ids": list(DFLASH_TAPS),
        "tap_mode": "block_readout",
    }
    for k, v in expected.items():
        if dc.get(k) != v:
            raise ValueError(f"Incompatible DFlash2 config {k}={dc.get(k)!r}, expected {v!r}")
    if not (dflash_dir / "model.safetensors").is_file():
        raise FileNotFoundError(f"Missing model.safetensors in {dflash_dir}")
    return cfg


def unpack_mxfp4(weight_u8: torch.Tensor, scale_u8: torch.Tensor) -> torch.Tensor:
    """Unpack OCP MXFP4 uint8 [..., K/2] + E8M0 uint8 [..., K/32] -> float16 [..., K]."""
    lo = (weight_u8 & 0x0F).long()
    hi = (weight_u8 >> 4).long()
    unpacked = torch.stack((FP4_E2M1_LUT[lo], FP4_E2M1_LUT[hi]), dim=-1)
    unpacked = unpacked.reshape(*weight_u8.shape[:-1], -1, 32)
    scale_f32 = (scale_u8.to(torch.int32) << 23).view(torch.float32)
    scale_f32 = torch.where(scale_u8 == 0, torch.zeros_like(scale_f32), scale_f32)
    return (unpacked * scale_f32.unsqueeze(-1)).reshape(*weight_u8.shape[:-1], -1).to(torch.float16)


class TekkenTokenizer:
    """Lightweight Mistral Tekken v15 tokenizer backed by tiktoken (no mistral_common needed)."""

    def __init__(self, tekken_path: Path):
        import tiktoken

        data = json.loads(Path(tekken_path).read_text(encoding="utf-8"))
        cfg = data["config"]
        self.num_special = int(cfg["default_num_special_tokens"])
        self.vocab_size = int(cfg["default_vocab_size"])
        self.special_by_str: dict[str, int] = {}
        self.special_by_id: dict[int, str] = {}
        for sp in data["special_tokens"]:
            rank = int(sp["rank"])
            tok = sp["token_str"]
            self.special_by_str[tok] = rank
            self.special_by_id[rank] = tok
        self.bos_id = self.special_by_str.get("<s>", 1)
        self.eos_id = self.special_by_str.get("</s>", 2)
        self.inst_start = self.special_by_str.get("[INST]", 3)
        self.inst_end = self.special_by_str.get("[/INST]", 4)
        mergeable: dict[bytes, int] = {}
        limit = self.vocab_size - self.num_special
        for entry in data["vocab"]:
            rank = int(entry["rank"])
            if rank >= limit:
                continue
            mergeable[base64.b64decode(entry["token_bytes"])] = rank
        self._enc = tiktoken.Encoding(
            name="tekken_v15",
            pat_str=cfg["pattern"],
            mergeable_ranks=mergeable,
            special_tokens={},
        )

    def encode_text(self, text: str) -> list[int]:
        return [tok + self.num_special for tok in self._enc.encode(text, disallowed_special=())]

    def encode_chat(self, prompt: str, system: str | None = None, *, no_think: bool = False) -> list[int]:
        ids = [self.bos_id]
        if system:
            sys_start = self.special_by_str.get("[SYSTEM_PROMPT]")
            sys_end = self.special_by_str.get("[/SYSTEM_PROMPT]")
            if sys_start is not None and sys_end is not None:
                ids.append(sys_start)
                ids.extend(self.encode_text(system))
                ids.append(sys_end)
        ids.append(self.inst_start)
        ids.extend(self.encode_text(prompt))
        ids.append(self.inst_end)
        if no_think:
            t_start = self.special_by_str.get("[THINK]")
            t_end = self.special_by_str.get("[/THINK]")
            if t_start is not None and t_end is not None:
                ids.extend((t_start, t_end))
        return ids

    def decode(self, ids: list[int], skip_special: bool = True) -> str:
        out: list[str] = []
        buf: list[int] = []

        def flush():
            if buf:
                out.append(self._enc.decode(buf))
                buf.clear()

        for tid in ids:
            if tid < self.num_special:
                flush()
                if not skip_special and tid in self.special_by_id:
                    out.append(self.special_by_id[tid])
            else:
                buf.append(tid - self.num_special)
        flush()
        return "".join(out)
