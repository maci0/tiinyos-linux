"""Compile prompt and single-token attention and expert graphs for the Pocket."""

import json
import sys
from dataclasses import fields
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import tiiny_ir as tir
from tiiny_craft import (
    CheckpointBinding,
    Embedding,
    FlashAttention,
    RoPE,
    Tensor,
    add,
    argmax,
    concat,
    exp,
    matmul,
    maximum,
    mul,
    nn,
    reduce_mean,
    relu,
    repeat_interleave,
    reshape,
    rsqrt,
    sigmoid,
    sign,
    silu,
    sqrt,
    sub,
    topk,
    transpose,
)
from tiiny_craft import (
    abs as absolute,
)
from tiiny_craft.ops.reduction import reduce_sum
from tiiny_craft.ops.tensor import Slice
from tiiny_craft.weights.ssfp import SSFPLinearWeights
from tiiny_export.exporters.common.craft import default_llm_build_options
from tiiny_export.exporters.common.craft.pipeline import (
    CraftExportPipeline,
    CraftGraphSpec,
    default_cpp_v2_build_options,
)
from tiiny_export.exporters.llm.qwen3_5_moe.craft.graph import (
    Qwen35MoeGraph,
    Qwen35MoePrecision,
)
from tiiny_export.exporters.llm.qwen3_5_moe.craft.model import (
    CachePorts,
    GDNCachePorts,
    Qwen35MoeAttention,
    Qwen35MoeCraftConfig,
    Qwen35MoeLinearAttention,
    Qwen35MoeRMSNorm,
    Qwen35MoeSparseMLP,
    _activation,
)
from tiiny_export.exporters.llm.qwen3_5_moe.craft.weights import register_constants


class Mixer(nn.Model):
    def __init__(self, final):
        self.down = nn.Linear(8192, 256, bits=8, bias=False)
        self.up = nn.Linear(256, 8192, bits=8, bias=False)
        self.scale = nn.Parameter((8192,))
        paths = {
            "down.weight": "input_mix_weight_down.weight",
            "up.weight": "input_mix_weight_up.weight",
            "scale": "hc_norm.weight",
        }
        if not final:
            self.inject = nn.Parameter((4, 8192))
            paths["inject"] = "block_inject_weight.weight"
        self.set_checkpoint_bindings(
            {k: CheckpointBinding(v) for k, v in paths.items()}
        )

    def mix(self, x, rows):
        groups = reshape(x, (rows, 4, 2048))
        rms = rsqrt(add(reduce_mean(mul(groups, groups), dim=2, keepdim=True), 1e-6))
        normalized = mul(
            reshape(mul(groups, rms), (rows, 8192)), add(self.scale.value(), 1.0)
        )
        weights = sigmoid(self.up(silu(mul(self.down(normalized), 0.25))))
        mixed = reduce_mean(reshape(mul(normalized, weights), (rows, 4, 2048)), dim=1)
        return mixed, normalized

    def forward(self, x: Tensor) -> Tensor:
        return self.mix(x, 1)[0]


class GatedMixer(Mixer):
    def forward(self, x: Tensor) -> tuple[Tensor, Tensor]:
        mixed, normalized = self.mix(x, 16)
        gates = reduce_sum(
            mul(
                reshape(normalized, (16, 1, 8192)),
                reshape(self.inject.value(), (1, 4, 8192)),
            ),
            dim=2,
        )
        return mixed, gates


class IndexBlock(nn.Model):
    def __init__(self):
        self.index_qk_proj = nn.Linear(2048, 640, bits=8, bias=False)
        self.q_layernorm = Qwen35MoeRMSNorm(128, eps=1e-6)
        self.k_layernorm = Qwen35MoeRMSNorm(128, eps=1e-6)
        self.rope = RoPE()

    def forward(self, x: Tensor, cos: Tensor, sin: Tensor) -> tuple[Tensor, Tensor]:
        projection = self.index_qk_proj(x)
        q = reshape(Slice(2, 0, 512)(projection), (1, 64, 4, 128))
        k = reduce_mean(reshape(Slice(2, 512, 640)(projection), (1, 16, 4, 128)), dim=2)
        q = transpose(self.q_layernorm(q), (0, 2, 1, 3))
        k = reshape(self.k_layernorm(k), (1, 1, 16, 128))
        query = self.rope(Slice(3, 0, 64)(q), cos, sin)
        key = self.rope(
            Slice(3, 0, 64)(k), Slice(2, 0, 64, 4)(cos), Slice(2, 0, 64, 4)(sin)
        )
        return transpose(
            concat((query, Slice(3, 64, 128)(q)), 3), (0, 2, 1, 3)
        ), concat((key, Slice(3, 64, 128)(k)), 3)


class PagedEmbedding(nn.Model):
    def __init__(self):
        self.key_proj = nn.Linear(2048, 8192, bits=8, bias=False)
        self.value_proj = nn.Linear(2048, 2048, bits=8, bias=False)
        self.key = nn.Parameter((8192,))
        self.query = nn.Parameter((8192,))
        self.conv = nn.Parameter((8192,))
        self.kernel = nn.Parameter((8192, 1, 4))
        self.set_checkpoint_bindings(
            {
                name: CheckpointBinding(f"norm_{name}.weight")
                for name in ("key", "query", "conv")
            }
            | {"kernel": CheckpointBinding("conv1d.weight")}
        )

    def forward(
        self, rows: Tensor, indices: Tensor, x: Tensor, history: Tensor
    ) -> tuple[Tensor, Tensor]:
        def norm(h, w):
            groups = reshape(h, (16, 4, 2048))
            rms = rsqrt(
                add(reduce_mean(mul(groups, groups), dim=2, keepdim=True), 1e-6)
            )
            return mul(mul(groups, rms), reshape(add(w, 1.0), (1, 4, 2048)))

        e = reshape(Embedding(256, 128)(indices, rows), (16, 2048))
        k = norm(self.key_proj(e), self.key.value())
        q = norm(x, self.query.value())
        score = mul(reduce_sum(mul(k, q), dim=2, keepdim=True), 2048**-0.5)
        gate = sigmoid(mul(sign(score), sqrt(maximum(absolute(score), 1e-6))))
        v = mul(gate, reshape(self.value_proj(e), (16, 1, 2048)))
        current = reshape(norm(v, self.conv.value()), (16, 8192))
        window = concat((history, current), 0)
        weights = transpose(reshape(self.kernel.value(), (8192, 4)), (1, 0))

        def tap(i):
            return mul(Slice(0, i * 3, i * 3 + 16)(window), Slice(0, i, i + 1)(weights))

        convolved = add(add(tap(0), tap(1)), add(tap(2), tap(3)))
        return add(x, add(reshape(v, (16, 8192)), silu(convolved))), current


class MixPipeline(CraftExportPipeline):
    def build_graphs(self):
        name = self.model_name
        final = name == "final"
        bindings = nn.ModelBindings()
        if name == "ple":
            stage = bindings.bind_model(PagedEmbedding(), prefix="layers.1.ple")
            spec = tir.TensorSpec
            builder = tir.GraphBuilder(
                {
                    "rows": spec((256, 128)),
                    "indices": spec((256,), "int32"),
                    "x": spec((16, 8192)),
                    "history": spec((9, 8192)),
                }
            )
        elif name.startswith("index"):
            stage = bindings.bind_model(
                IndexBlock(), prefix=f"layers.{int(name[5:])}.self_attn.indexer"
            )
            trig = tir.TensorSpec((1, 1, 64, 64))
            builder = tir.GraphBuilder(
                {"x": tir.TensorSpec((1, 64, 2048)), "cos": trig, "sin": trig}
            )
        elif final:
            stage = bindings.bind_model(Mixer(True), prefix="hyper_connection_mixer")
        else:
            side = "attn" if name.startswith("pre") else "mlp"
            stage = bindings.bind_model(
                GatedMixer(False),
                prefix=f"layers.{int(name[3:])}.{side}_hyper_connection",
            )
        if not name.startswith(("index", "ple")):
            builder = tir.GraphBuilder(
                {"x": tir.TensorSpec((1 if final else 16, 8192))}
            )
        result = builder.call(stage, *builder.inputs, outputs=1 if final else 2)
        outputs = (
            {"output": result[0], "gate": result[1]}
            if isinstance(result, tuple)
            else {"output": result}
        )
        return [
            CraftGraphSpec(
                component=name,
                bucket=1,
                name=name,
                weight_group=name,
                program=builder.build(outputs),
                registry=bindings.finish(),
                compile_options=default_cpp_v2_build_options(jobs=2),
            )
        ]


class TokenLookup(nn.Model):
    def __init__(self):
        self.embed_tokens = nn.Embedding(248320, 2048)

    def forward(self, ids: Tensor) -> Tensor:
        return self.embed_tokens(ids)


class OutputHead(nn.Model):
    def __init__(self):
        self.lm_head = nn.Linear(2048, 248320, bits=8, bias=False)

    def forward(self, hidden: Tensor) -> Tensor:
        return argmax(self.lm_head(hidden), dim=-1)


CONTEXT = 4096


class Rank(nn.Model):
    def forward(self, query: Tensor, keys: Tensor, mask: Tensor) -> Tensor:
        scores = relu(matmul(query, transpose(keys, (0, 2, 1))))
        total = reduce_sum(reshape(scores, (1, 64, 4, CONTEXT // 4)), dim=2)
        return topk(add(total, mask), 512, algorithm="xh2_vp")[1]


class Inject(nn.Model):
    def forward(self, skip: Tensor, gate: Tensor, value: Tensor) -> Tensor:
        return add(
            skip,
            reshape(
                mul(reshape(mul(sigmoid(mul(gate, 0.25)), 2.0), (16, 4, 1)), value),
                (16, 1, 8192),
            ),
        )


class ExtraPipeline(CraftExportPipeline):
    def build_graphs(self):
        spec = tir.TensorSpec
        name = self.model_name
        model, inputs = {
            "tokens": (TokenLookup, {"ids": spec((1, 256), "int32")}),
            "head": (OutputHead, {"hidden": spec((1, 1, 2048))}),
            "rank": (
                Rank,
                {
                    "query": spec((1, 256, 128)),
                    "keys": spec((1, CONTEXT // 4, 128)),
                    "mask": spec((1, 64, CONTEXT // 4)),
                },
            ),
            "inject": (
                Inject,
                {
                    "skip": spec((16, 1, 8192)),
                    "gate": spec((16, 4)),
                    "value": spec((16, 1, 2048)),
                },
            ),
        }[name]
        bindings = nn.ModelBindings()
        stage = (
            model().as_block()
            if name in ("inject", "rank")
            else bindings.bind_model(model())
        )
        builder = tir.GraphBuilder(inputs)
        result = builder.call(stage, *builder.inputs, outputs=1)
        if isinstance(result, tuple):
            raise TypeError("Expected one output")
        return [
            CraftGraphSpec(
                component=name,
                bucket=1,
                name=name,
                weight_group=name,
                program=builder.build({"output": result}),
                registry=bindings.finish(),
                compile_options=default_cpp_v2_build_options(jobs=2),
            )
        ]


class LinearBlock(nn.Model):
    def __init__(self, cfg):
        self.linear_attn = Qwen35MoeLinearAttention(cfg, sequence_length=1, bits=8)

    def forward(
        self, hidden: Tensor, current: Tensor, ports: GDNCachePorts[Tensor]
    ) -> tuple[Tensor, Tensor, Tensor]:
        # One unpadded token. This checkpoint gates the normalized output with sigmoid.
        gdn = self.linear_attn
        mixed = transpose(gdn.in_proj_qkv(hidden), (0, 2, 1))
        window = concat((ports.conv, mixed), 2)
        conv = _activation(gdn.conv1d.forward(window), "silu")
        qkv = transpose(conv, (0, 2, 1))
        q = reshape(Slice(2, 0, 2048)(qkv), (1, 16, 1, 128))
        k = reshape(Slice(2, 2048, 4096)(qkv), (1, 16, 1, 128))
        v = reshape(Slice(2, 4096, 8192)(qkv), (1, 32, 1, 128))
        q = gdn.norm_l2(repeat_interleave(q, 2, dim=1))
        k = gdn.norm_l2(repeat_interleave(k, 2, dim=1))
        q = mul(q, tir.constant("model.gdn.chunk_scale", tir.TensorSpec((1,))))
        beta = reshape(_activation(gdn.in_proj_b(hidden), "sigmoid"), (1, 32, 1))
        dt = _activation(add(gdn.in_proj_a(hidden), gdn.dt_bias.value()), "softplus")
        decay = mul(exp(reshape(gdn.A_log.value(), (1, 1, 32))), dt)
        decay = mul(decay, tir.constant("model.gdn.minus_one", tir.TensorSpec((1,))))
        if gdn.recurrent_scan is None:
            raise ValueError("Expected a single-token recurrent scan")
        state = gdn.recurrent_scan(
            q, k, v, reshape(decay, (1, 32, 1)), beta, ports.state
        )
        context = reduce_sum(
            mul(state, reshape(q, (1, 32, 128, 1))), dim=2, keepdim=True
        )
        norm = gdn.norm.forward(reshape(context, (1, 1, 32, 128)))
        gate = _activation(gdn.in_proj_z(hidden), "sigmoid")
        output = gdn.out_proj(mul(reshape(norm, (1, 1, 4096)), gate))
        return output, gdn.conv_cache_slice(window, current), state


class LinearPrefill(nn.Model):
    """Four 64-token delta-rule tiles with in-place recurrent state."""

    def __init__(self, cfg):
        self.linear_attn = Qwen35MoeLinearAttention(cfg, sequence_length=256, bits=8)

    def forward(
        self,
        hidden: Tensor,
        current: Tensor,
        mask: Tensor,
        ports: GDNCachePorts[Tensor],
    ) -> tuple[Tensor, Tensor]:
        g = self.linear_attn
        if g.chunk_scan is None or g.chunk_inverse is None:
            raise ValueError("Expected chunk attention")
        history = concat((ports.conv, transpose(g.in_proj_qkv(hidden), (0, 2, 1))), 2)
        packed = transpose(_activation(g.conv1d.forward(history), "silu"), (0, 2, 1))

        def tile(value):
            return reshape(transpose(value, (0, 2, 1, 3)), (1, 32, 4, 64, 128))

        def paired(start):
            x = reshape(Slice(2, start, start + 2048)(packed), (1, 256, 16, 128))
            return tile(g.norm_l2(repeat_interleave(x, 2, dim=2)))

        def constant(name, shape, dtype="float16"):
            return tir.constant("model.gdn." + name, tir.TensorSpec(shape, dtype))

        q = mul(paired(0), constant("chunk_scale", (1,)))
        k = paired(2048)
        v = tile(reshape(Slice(2, 4096, 8192)(packed), (1, 256, 32, 128)))

        def masked(x):
            return reshape(transpose(mul(x, mask), (0, 2, 1)), (1, 32, 4, 64))

        # Zero updates and log-decay keep the final state unchanged on padding.
        beta = reshape(
            masked(_activation(g.in_proj_b(hidden), "sigmoid")), (1, 32, 4, 64, 1)
        )
        dt = _activation(add(g.in_proj_a(hidden), g.dt_bias.value()), "softplus")
        rates = mul(
            exp(reshape(g.A_log.value(), (1, 1, 32))), constant("minus_one", (1,))
        )
        cumulative = g.cumsum(
            masked(mul(dt, rates)),
            SSFPLinearWeights(
                constant("cumsum.mantissa", (1, 64, 64), "int8"),
                constant("cumsum.scale", (1, 1, 64)),
            ),
        )
        incl = constant("mask_incl", (64, 64))
        rows = reshape(cumulative, (1, 32, 4, 64, 1))
        diff = sub(rows, transpose(rows, (0, 1, 2, 4, 3)))
        decay = mul(incl, _activation(mul(diff, incl), "exp"))
        scaled = mul(k, beta)
        products = matmul(scaled, transpose(k, (0, 1, 2, 4, 3)))
        lower = mul(mul(products, decay), constant("mask_strict", (64, 64)))
        inverse = g.chunk_inverse(mul(lower, -1.0), constant("eye8", (1024, 8, 8)))
        values = matmul(inverse, mul(v, beta))
        keys = matmul(inverse, mul(scaled, _activation(rows, "exp")))
        core = g.chunk_scan(q, k, values, keys, decay, incl, cumulative, ports.state)
        norm = g.norm(transpose(reshape(core, (1, 32, 256, 128)), (0, 2, 1, 3)))
        gated = mul(
            reshape(norm, (1, 256, 4096)), _activation(g.in_proj_z(hidden), "sigmoid")
        )
        return g.out_proj(gated), g.conv_cache_slice(history, current)


class FullBlock(nn.Model):
    def __init__(self, cfg, n):
        self.n = n
        self.self_attn = Qwen35MoeAttention(
            cfg, sequence_length=n, context_length=CONTEXT, bits=8, qkvp_bits=8
        )

    def forward(
        self,
        hidden: Tensor,
        valid: Tensor,
        current: Tensor,
        cos: Tensor,
        sin: Tensor,
        mask: Tensor,
        ports: CachePorts[Tensor],
    ) -> Tensor:
        attn = self.self_attn
        n = self.n

        def heads(t, count, dim):
            return transpose(reshape(t, (1, n, count, dim)), (0, 2, 1, 3))

        qg = heads(attn.q_proj(hidden), 16, 512)
        q = attn.q_norm(Slice(3, 0, 256)(qg))
        gate = _activation(Slice(3, 256, 512)(qg), "sigmoid")
        k = attn.k_norm(heads(attn.k_proj(hidden), 2, 256))
        v = heads(attn.v_proj(hidden), 2, 256)

        def rotate(x):
            rotated = attn.rope(Slice(3, 0, 64)(x), cos, sin)
            return concat((rotated, Slice(3, 64, 256)(x)), 3)

        keys = attn.cache(
            rotate(k), ports.key, valid_length=valid, current_length=current
        )
        values = attn.cache(v, ports.value, valid_length=valid, current_length=current)
        context = FlashAttention(num_heads=16, num_kv_heads=2, is_causal=False)(
            rotate(q),
            keys,
            values,
            past_seq_length=valid,
            current_input_length=current,
            mask=mask,
        )
        return attn.o_proj(
            reshape(transpose(mul(context, gate), (0, 2, 1, 3)), (1, n, 4096))
        )


class AttentionPipeline(CraftExportPipeline):
    def build_graphs(self):
        return [self.graph(n) for n in (1, 256)]

    def graph(self, n):
        text = json.loads((self.model_dir / "config.json").read_text())["text_config"]
        text.update(
            text["rope_parameters"],
            rotary_dim=64,
            intermediate_size=text["shared_expert_intermediate_size"],
        )
        cfg = Qwen35MoeCraftConfig(
            **{
                f.name: text[f.name]
                for f in fields(Qwen35MoeCraftConfig)
                if f.name in text
            }
        )
        idx = int(self.model_name[4:])
        linear = cfg.layer_types[idx] == "linear_attention"
        precision = Qwen35MoePrecision.from_quant(
            int8=True, quant_groups=None, cache_hmfp=False
        )
        graph = Qwen35MoeGraph(cfg, n, CONTEXT, precision)
        bindings = nn.ModelBindings()
        stage = bindings.bind_model(
            (LinearBlock(cfg) if n == 1 else LinearPrefill(cfg))
            if linear
            else FullBlock(cfg, n),
            prefix="layers",
            indices=(idx,),
            layer_ports=graph.linear_cache_specs() if linear else graph.full_ports(),
        )
        if linear and n > 1:
            builder = tir.GraphBuilder(
                {
                    "hidden": graph.hidden_spec(),
                    "current": graph.length_spec(),
                    "mask": tir.TensorSpec((1, n, 1)),
                }
            )
            results = builder.call(stage, *builder.inputs, outputs=2)
            if not isinstance(results, tuple):
                raise TypeError("Expected context and convolution state")
            program = builder.build({"output": results[0], f"conv_{idx}": results[1]})
        elif linear:
            builder = tir.GraphBuilder(
                {"hidden": graph.hidden_spec(), "current": graph.length_spec()}
            )
            results = builder.call(stage, *builder.inputs, outputs=3)
            if not isinstance(results, tuple):
                raise TypeError("Expected attention, convolution and recurrent state")
            out, conv, state = results
            program = builder.build(
                {"output": out, f"conv_{idx}": conv, f"state_{idx}": state}
            )
        else:
            trig = tir.TensorSpec((1, 1, n, 64))
            builder = tir.GraphBuilder(
                {
                    "hidden": graph.hidden_spec(),
                    "valid": graph.length_spec(),
                    "current": graph.length_spec(),
                    "cos": trig,
                    "sin": trig,
                    "mask": tir.TensorSpec((1, 1, n, CONTEXT)),
                }
            )
            out = builder.call(stage, *builder.inputs, outputs=1)
            if isinstance(out, tuple):
                raise TypeError("Expected one attention output")
            program = builder.build({"output": out})
        register_constants(graph, bindings.registry)
        return CraftGraphSpec(
            component="attention",
            bucket=n,
            name=self.model_name if n == 1 else self.model_name + "_prefill",
            weight_group="attention",
            program=program,
            registry=bindings.finish(),
            compile_options=default_llm_build_options(
                num_layers=1,
                cache_hmfp=False,
                opt_level=2,
                subgraph_level=0,
                intrinsic_mode=True,
                loop_layout=None,
            ),
        )


class Experts(nn.Model):
    def __init__(self, cfg):
        self.mlp = Qwen35MoeSparseMLP(cfg, bits=4, shared_bits=8)

    def forward(self, hidden: Tensor) -> Tensor:
        return self.mlp.forward(hidden)


class ExpertPipeline(CraftExportPipeline):
    def build_graphs(self):
        return [self.graph(n) for n in (1, 256)]

    def graph(self, n):
        cfg = json.loads((self.model_dir / "config.json").read_text())["text_config"]
        if cfg["model_type"] != "qwen4_moe_text":
            raise ValueError("Expected Qwen4 MoE text config")
        cfg["intermediate_size"] = cfg["shared_expert_intermediate_size"]
        bindings = nn.ModelBindings()
        index = int(self.model_name.removeprefix("layer"))
        stage = bindings.bind_model(
            Experts(SimpleNamespace(**cfg)),
            prefix="model.language_model.layers",
            indices=(index,),
        )
        builder = tir.GraphBuilder(
            {"hidden": tir.TensorSpec((1, n, cfg["hidden_size"]))}
        )
        result = builder.call(stage, *builder.inputs, outputs=1)
        if isinstance(result, tuple):
            raise TypeError("Expected one output")
        program = builder.build({"output": result})
        return CraftGraphSpec(
            component="mlp",
            bucket=n,
            name=self.model_name if n == 1 else self.model_name + "_prefill",
            weight_group="mlp",
            program=program,
            registry=bindings.finish(),
            compile_options=default_cpp_v2_build_options(jobs=2),
        )


if __name__ == "__main__":
    source, dest, component = sys.argv[1:]
    name = Path(component).name
    if component.startswith("long/"):
        CONTEXT = 262144
    if component == "rank8192/rank":
        CONTEXT = 8192
    pipeline = (
        AttentionPipeline
        if name.startswith("attn")
        else ExpertPipeline
        if name.startswith("layer")
        else MixPipeline
        if name.startswith(("pre", "mid", "final", "index", "ple"))
        else ExtraPipeline
    )
    with TemporaryDirectory(dir=dest) as cache:
        # Reuse identical compiled blocks, keeping checkpoint weight caches private.
        if (Path(dest) / ".compile").is_dir():
            (Path(cache) / "sdk").symlink_to(
                (Path(dest) / ".compile").resolve(), target_is_directory=True
            )
        pipeline(model_dir=source, model_name=name).export_bundle(
            output_dir=Path(dest) / component, cache_dir=cache
        )
