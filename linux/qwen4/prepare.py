"""Split host tensors from the expert weights and keep n-grams memory-mappable."""

import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from safetensors import safe_open
from safetensors.torch import save_file


def prepare(source: Path, output: Path):
    weights = json.loads((source / "model.safetensors.index.json").read_text())[
        "weight_map"
    ]
    cfg = json.loads((source / "config.json").read_text())["text_config"]
    expected = {
        "model_type": "qwen4_moe_text",
        "num_hidden_layers": 40,
        "hidden_size": 2048,
        "num_experts": 256,
        "num_experts_per_tok": 8,
        "moe_intermediate_size": 512,
        "shared_expert_intermediate_size": 512,
        "split_ngram_parts": 128,
        "output_gate_type": "sigmoid",
        "linear_conv_kernel_dim": 4,
        "linear_num_key_heads": 16,
        "linear_num_value_heads": 32,
        "linear_key_head_dim": 128,
        "linear_value_head_dim": 128,
        "num_attention_heads": 16,
        "num_key_value_heads": 2,
        "head_dim": 256,
        "attention_bias": False,
        "indexer_budget": 2048,
        "indexer_n_heads": 4,
        "indexer_kv_heads": 1,
        "indexer_head_dim": 128,
        "indexer_compress_ratio": 4,
        "vocab_size": 248320,
        "hc_count": 4,
        "hc_lowrank": 256,
        "ple_layer_ids": [2],
        "ple_embed_dim": 2048,
        "ple_conv_kernel_size": 4,
        "heads_per_ngram": 8,
        "ngram_size": 3,
        "rms_norm_eps": 1e-6,
        "layer_types": (["linear_attention"] * 3 + ["full_attention"]) * 10,
    }
    for key, value in expected.items():
        if cfg.get(key) != value:
            raise ValueError(f"Expected {key}={value}")
    if (
        cfg.get("norm_topk_prob", True) is not True
        or cfg.get("hidden_act", "silu") != "silu"
    ):
        raise ValueError("Expected normalized routing and SiLU")
    if cfg["rope_parameters"].get("partial_rotary_factor") != 0.25:
        raise ValueError("Expected a 64-channel rotary embedding")
    output.mkdir(parents=True)
    prefix = "model.language_model."
    host = {}
    grams = {}
    for key, filename in weights.items():
        if Path(filename).name != filename or not filename.endswith(".safetensors"):
            raise ValueError("Invalid shard path")
        if not (key.startswith(prefix) or key == "lm_head.weight") or ".mlp." in key:
            continue
        if ".ngram_embedding.shard_" in key:
            grams[key] = filename
            continue
        with safe_open(source / filename, framework="pt") as shard:
            host[key.removeprefix(prefix)] = shard.get_tensor(key)
    if len(grams) != cfg["split_ngram_parts"] or "lm_head.weight" not in host:
        raise ValueError("Missing language head or n-gram shards")
    (output / "grams").mkdir()
    for filename in set(grams.values()):
        shutil.copyfile(source / filename, output / "grams" / filename)
    save_file(host, output / "compiler.safetensors")
    # The runner needs only the n-gram hash buffers after compilation.
    hashes = {
        k: v for k, v in host.items() if k.startswith("layers.1.ple.ple_embedding.")
    }
    if len(hashes) != 3:
        raise ValueError("Missing n-gram hash buffers")
    save_file(hashes, output / "host.safetensors")
    (output / "grams.json").write_text(json.dumps(grams))
    shutil.copyfile(source / "config.json", output / "config.json")
    tokenizer = output / "tokenizer-compat"
    tokenizer.mkdir()
    for name in (
        "tokenizer.json",
        "tokenizer_config.json",
        "chat_template.jinja",
        "vocab.json",
        "merges.txt",
    ):
        shutil.copyfile(source / "tokenizer-compat" / name, tokenizer / name)
    shutil.copyfile(Path(__file__).with_name("run.py"), output / "run.py")


def components():
    for i in range(40):
        yield f"layer{i}"
        yield f"attn{i}"
        yield f"pre{i}"
        yield f"mid{i}"
        if i % 4 == 3:
            yield f"index{i}"
            yield f"long/attn{i}"
    yield from (
        "tokens",
        "head",
        "final",
        "rank",
        "long/rank",
        "rank8192/rank",
        "inject",
        "ple",
    )


def compile_layers(source: Path, output: Path):
    # The host tensor file uses the unprefixed layer names bound by the attention graphs.
    (output / ".compile").mkdir()
    (output / "long").mkdir()
    (output / "rank8192").mkdir()
    with TemporaryDirectory(dir=output) as folder:
        host = Path(folder)
        (output / "compiler.safetensors").rename(host / "model.safetensors")
        shutil.copyfile(output / "config.json", host / "config.json")

        def compile_one(name):
            checkpoint = source if name.startswith("layer") else host
            subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("export.py")),
                    str(checkpoint),
                    str(output),
                    name,
                ],
                check=True,
            )
            print(f"Compiled {name}", flush=True)

        with ThreadPoolExecutor(2) as workers:
            list(workers.map(compile_one, components()))
    shutil.rmtree(output / ".compile")


def write_manifest(output: Path):
    manifest = {"model_type": "qwen4_35b_a3b", "components": {}, "weight_packages": {}}
    for name in components():
        index = output / name / "weights.bin.json"
        spec = json.loads(index.read_text())
        binary = index.with_name("weights.bin")
        if spec["binary_size"] != binary.stat().st_size:
            raise ValueError(f"Incomplete weights for {name}")
        stem = Path(name).name
        graphs = [stem]
        if stem.startswith(("attn", "layer")):
            graphs.append(stem + "_prefill")
        files = [g + "_graph.strip.hmm" for g in graphs]
        if sorted(g["file"] for g in spec["graphs"]) != sorted(files):
            raise ValueError(f"Unexpected graphs for {name}")
        for graph, file in zip(graphs, files, strict=True):
            if (
                not (index.parent / "ports" / (graph + ".json")).is_file()
                or not (index.parent / file).stat().st_size
            ):
                raise ValueError(f"Incomplete graph for {graph}")
        manifest["components"][name] = [
            {"active_hmm": name + "/" + file} for file in files
        ]
        manifest["weight_packages"][name] = {
            "index": str(index.relative_to(output)),
            "data": str(binary.relative_to(output)),
        }
    (output / "artifacts.json").write_text(json.dumps(manifest))


if __name__ == "__main__":
    checkpoint, dest = map(Path, sys.argv[1:])
    try:
        prepare(checkpoint, dest)
        compile_layers(checkpoint, dest)
        write_manifest(dest)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Export failed: {error}")
