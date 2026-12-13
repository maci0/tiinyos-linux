"""Single-request text generation on the Pocket NPU."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import torch
from safetensors import safe_open
from transformers import AutoTokenizer
from transformers.models.qwen4_moe.modeling_qwen4_moe import (
    Qwen4MoeTextConfig,
    Qwen4MoeTextNGramEmbedding,
    Qwen4MoeTextRotaryEmbedding,
)


class GramRows(torch.nn.Module):
    """Keep the 41 GB embedding on disk. Its checkpoint is split on axis zero."""

    def __init__(self, root: Path):
        super().__init__()
        shards = json.loads((root / "grams.json").read_text())
        self.parts = []
        for i, key in enumerate(
            sorted(shards, key=lambda k: int(k.split("shard_")[1].split(".")[0]))
        ):
            if not key.endswith(f".shard_{i}.weight"):
                raise ValueError("Non-contiguous embedding shards")
            name = shards[key]
            if Path(name).name != name:
                raise ValueError("Invalid embedding path")
            with safe_open(root / "grams" / name, framework="pt") as f:
                self.parts.append(f.get_tensor(key))
        if len(self.parts) != 128 or any(
            part.shape != self.parts[0].shape for part in self.parts
        ):
            raise ValueError("Expected 128 equally sized embedding shards")

    def forward(self, ids):
        rows = self.parts[0].shape[0]
        flat = ids.flatten()
        if flat.numel() < 256:
            return torch.stack(
                [self.parts[i // rows][i % rows] for i in flat.tolist()]
            ).reshape(*ids.shape, -1)
        # Group page faults by shard and restore caller order after parallel reads.
        order = (flat // rows).argsort()
        sorted_ids = flat[order]
        shards, counts = torch.unique_consecutive(
            sorted_ids // rows, return_counts=True
        )

        def read(item):
            shard, offsets = item
            return self.parts[shard].index_select(0, offsets)

        jobs = zip(
            shards.tolist(), (sorted_ids % rows).split(counts.tolist()), strict=True
        )
        with ThreadPoolExecutor(4) as pool:
            values = torch.cat(list(pool.map(read, jobs)))
        result = torch.empty_like(values)
        result[order] = values
        return result.reshape(*ids.shape, -1)


class ResidentRows(torch.nn.Module):
    """Quantize once at startup so generation needs no checkpoint reads."""

    def __init__(self, source: GramRows):
        super().__init__()
        rows, width = source.parts[0].shape
        total = rows * len(source.parts)
        required = total * (width + 4)
        available = next(
            int(line.split()[1]) * 1024
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.startswith("MemAvailable:")
        )
        # Leave room for the runtime, attention buffers and other device services.
        if available < required + (4 << 30):
            raise MemoryError(
                "Insufficient available RAM for --resident-int8. Omit it to use disk-backed embeddings."
            )
        self.codes = torch.empty((total, width), dtype=torch.int8)
        self.scales = torch.empty((total, 1), dtype=torch.float32)
        offset = 0
        for part in source.parts:
            for block in part.split(32768):
                x = block.float()
                end = offset + len(x)
                scale = (
                    x.abs()
                    .amax(dim=1, keepdim=True)
                    .div_(127)
                    .clamp_min_(torch.finfo(torch.float32).tiny)
                )
                self.scales[offset:end].copy_(scale)
                self.codes[offset:end].copy_(x.div(scale).round_().clamp_(-127, 127))
                offset = end

    def forward(self, ids):
        return self.codes[ids].float() * self.scales[ids]


class NativeGraph(torch.nn.Module):
    def __init__(self, root, name):
        super().__init__()
        from tiiny_example.common.session import CraftSession, load_session, load_tcim

        tcim = load_tcim()
        folder = root / name
        self.manager = tcim.runtime.WeightManager(0)
        with tcim.runtime.WeightPackage(str(folder / "weights.bin.json")) as weights:
            weights.install(self.manager)

        def open_graph(graph):
            session = load_session(
                folder / f"{graph}_graph.strip.hmm",
                self.manager,
                ports_path=folder / "ports" / f"{graph}.json",
                tcim=tcim,
            )
            if not isinstance(session, CraftSession):
                raise TypeError("Expected a graph with named ports")
            return session

        self.session = open_graph(name)
        if name.startswith(("layer", "attn")):
            self.prefill = open_graph(name + "_prefill")
            if name.startswith("attn"):
                self.session.bind_shared_caches(self.prefill)


def padded(rows, count):
    if len(rows) == count:
        return rows
    return torch.nn.functional.pad(rows, (0, 0, 0, count - len(rows)))


class NativeIndex:
    """Four tokens form one key. Only completed groups compete for the 512 slots."""

    def __init__(self, root, index, rank, short_rank=None):
        self.project = NativeGraph(root, f"index{index}")
        self.rank = rank
        self.short_rank = short_rank

    def reset(self, context=4096):
        self.keys = torch.zeros(1, context // 4, 128, dtype=torch.float16)
        self.tail = None

    def masks(self, hidden, positions, start):
        values = (hidden[0], positions[0][0], positions[1][0])
        if self.tail is not None:
            values = tuple(
                torch.cat((old, new))
                for old, new in zip(self.tail, values, strict=True)
            )
        offset = start % 4
        selected = []
        self.tail = None
        for j in range(0, len(values[0]), 64):
            base = start - offset + j
            parts = tuple(x[j : j + 64] for x in values)
            size = len(parts[0])
            if size % 4:
                self.tail = tuple(x[-(size % 4) :].clone() for x in parts)
            x, cos, sin = (padded(x, 64) for x in parts)
            result = self.project.session.run_named(
                {"x": x[None], "cos": cos[None, None], "sin": sin[None, None]}
            )
            group = base // 4
            self.keys[0, group : group + size // 4] = result["gate"][0, 0, : size // 4]
            first = max(start, 2048) - base
            if first >= size:
                continue
            # Each query sees only groups complete at its own position.
            counts = (base + torch.arange(1, 65)) // 4
            rank = self.rank
            keys = self.keys
            short_rank = getattr(self, "short_rank", None)
            if base + size <= 8192 and short_rank is not None:
                rank = short_rank
                keys = keys[:, :2048]
            valid = (torch.arange(keys.shape[1]) >= counts[:, None]).half() * -65504
            best = rank.session.run_named(
                {
                    "query": result["output"].reshape(1, 256, 128),
                    "keys": keys,
                    "mask": valid[None],
                }
            )["output"]
            selected.append(best[0, max(first, 0) : size].long())
        return torch.cat(selected) if selected else None


class NativeAttention(NativeGraph):
    context = 4096

    def __init__(self, root, index, indexer=None, context=4096):
        self.context = context
        super().__init__(root, f"attn{index}")
        self.indexer = indexer
        if indexer is None and len(self.session.port_map.state_output_pairs) != 2:
            raise ValueError("Missing recurrent state bindings")
        self.session.set_input("current", torch.ones(1, dtype=torch.int32))

    def reset(self, length):
        self.position = 0
        self.use_indexer = self.indexer is not None and length > 2048
        self.session.reset_caches()
        if self.indexer is not None and self.use_indexer:
            self.indexer.reset(self.context)

    def causal_mask(self, capacity, n, groups):
        mask = torch.full((capacity, self.context), -65504.0, dtype=torch.float16)
        dense = n if groups is None else n - len(groups)
        if dense:
            mask[:dense, : self.position + dense].triu_(self.position + 1)
        if groups is not None:
            sparse = mask[dense:n]
            sparse.view(-1, self.context // 4, 4).scatter_(
                1, groups[:, :, None].expand(-1, -1, 4), 0
            )
            # Include unfinished groups without constructing another full mask.
            end = self.position + torch.arange(dense + 1, n + 1)
            for offset in range(3):
                rows = end % 4 > offset
                sparse[rows, end[rows] - 1 - offset] = 0
        return mask[None, None]

    def forward(self, hidden, positions):
        capacity = 1 if hidden.shape[1] == 1 else 256
        session = self.session if capacity == 1 else self.prefill
        outputs = []
        for i in range(0, hidden.shape[1], capacity):
            chunk = hidden[:, i : i + capacity]
            n = chunk.shape[1]
            session.set_input("hidden", padded(chunk[0], capacity)[None])
            if capacity > 1:
                session.set_input("current", torch.tensor([n], dtype=torch.int32))
            if self.indexer is not None:
                pos = tuple(t[:, i : i + n] for t in positions)
                groups = (
                    self.indexer.masks(chunk, pos, self.position)
                    if self.use_indexer
                    else None
                )
                session.set_input("mask", self.causal_mask(capacity, n, groups))
                session.set_input(
                    "valid", torch.tensor([self.position], dtype=torch.int32)
                )
                for name, t in zip(("cos", "sin"), pos, strict=True):
                    session.set_input(name, padded(t[0], capacity)[None, None])
            elif capacity > 1:
                session.set_input(
                    "mask", (torch.arange(capacity) < n).half().view(1, capacity, 1)
                )
            session.model.run()
            session.model.sync()
            outputs.append(session.output("output")[:, :n])
            self.position += n
        return torch.cat(outputs, dim=1)


class RowIDs(torch.nn.Module):
    """Use the checkpoint hash function, deferring lookup to the NPU."""

    weight = torch.empty(0)

    def forward(self, ids):
        return ids.unsqueeze(-1)


class NativePLE(NativeGraph):
    def __init__(self, root, cfg, resident_int8=False):
        super().__init__(root, "ple")
        source = GramRows(root)
        self.rows = ResidentRows(source) if resident_int8 else source
        with torch.device("meta"):
            self.hashes = Qwen4MoeTextNGramEmbedding(cfg, cfg.ple_embed_dim, 1)
        self.hashes.set_submodule("ngram_embedding", RowIDs(), strict=True)
        prefix = "layers.1.ple.ple_embedding."
        with safe_open(root / "host.safetensors", framework="pt") as f:
            self.hashes.load_state_dict(
                {key: f.get_tensor(prefix + key) for key in self.hashes.state_dict()},
                assign=True,
            )

    @torch.inference_mode()
    def prepare(self, ids, start):
        if start == 0:
            self.history = torch.zeros(9, 8192, dtype=torch.float16)
            self.tail = ids[:, :0]
        context = torch.cat((self.tail, ids), dim=1)
        self.tail = context[:, -2:].clone()
        indices = self.hashes(context, cache=None)[:, -ids.shape[1] :]
        unique, slots_by_token = torch.unique(indices[0], return_inverse=True)
        return unique, slots_by_token, self.rows(unique).half()

    def forward(self, hidden, pages):
        unique, slots_by_token, rows = pages
        chunks = []
        for j in range(0, hidden.shape[1], 16):
            x = hidden[0, j : j + 16]
            used, inverse = torch.unique(
                slots_by_token[j : j + 16].flatten(), return_inverse=True
            )
            current = unique[used]
            if not torch.equal(current, getattr(self, "resident", unique[:0])):
                self.session.set_input("rows", padded(rows[used], 256))
                self.resident = current
            slots = torch.nn.functional.pad(inverse.int(), (0, 256 - inverse.numel()))
            result = self.session.run_named(
                {
                    "indices": slots,
                    "x": padded(x, 16),
                    "history": self.history,
                }
            )
            chunks.append(result["output"][: len(x)])
            self.history = torch.cat((self.history, result["gate"][: len(x)]))[
                -9:
            ].clone()
        return torch.cat(chunks)[None]


class NativeMixer(NativeGraph):
    def forward(self, x):
        results = [
            self.session.run_named({"x": padded(rows, 16)}) for rows in x[0].split(16)
        ]
        return (
            torch.cat([part["output"] for part in results])[: x.shape[1]][None],
            torch.cat([part["gate"] for part in results]),
        )


class NativeInject(NativeGraph):
    def forward(self, skip, gate, value):
        result = []
        for j in range(0, skip.shape[1], 16):
            a = padded(skip[0, j : j + 16], 16)
            b = padded(value[0, j : j + 16], 16)
            result.append(
                self.session.run_named(
                    {"skip": a[:, None], "value": b[:, None], "gate": gate[j : j + 16]}
                )["output"]
            )
        return torch.cat(result)[: skip.shape[1]].transpose(0, 1).contiguous()


class Runtime:
    context = 4096

    def __init__(self, root, *, resident_int8=False, context=4096):
        if context not in (4096, 262144):
            raise ValueError("Expected a 4096 or 262144 token cache")
        self.context = context
        full_root = root if context == 4096 else root / "long"
        if not (full_root / "rank").is_dir():
            raise ValueError(
                "Missing attention graphs for this context. Re-export the bundle."
            )
        self.tokenizer = AutoTokenizer.from_pretrained(
            root / "tokenizer-compat", local_files_only=True
        )
        cfg = Qwen4MoeTextConfig(
            **json.loads((root / "config.json").read_text())["text_config"]
        )
        if self.tokenizer is None:
            raise ValueError("Missing tokenizer")
        self.eos = cfg.eos_token_id
        self.rotary = Qwen4MoeTextRotaryEmbedding(cfg)
        self.ple = NativePLE(root, cfg, resident_int8)
        self.reader = ThreadPoolExecutor(1)
        self.tokens = NativeGraph(root, "tokens")
        self.head = NativeGraph(root, "head")
        self.final = NativeGraph(root, "final")
        self.inject = NativeInject(root, "inject")
        rank = NativeGraph(full_root, "rank")
        short_root = root / "rank8192"
        short_rank = (
            NativeGraph(short_root, "rank")
            if context > 4096 and (short_root / "rank").is_dir()
            else None
        )
        self.layers = []
        if cfg.layer_types is None:
            raise ValueError("Missing layer types")
        for i, kind in enumerate(cfg.layer_types):
            index = (
                NativeIndex(root, i, rank, short_rank)
                if kind != "linear_attention"
                else None
            )
            self.layers.append(
                (
                    NativeMixer(root, f"pre{i}"),
                    NativeAttention(
                        full_root if index is not None else root, i, index, context
                    ),
                    NativeMixer(root, f"mid{i}"),
                    NativeGraph(root, f"layer{i}"),
                )
            )

    def step(self, ids, start):
        if start < 0 or start + ids.shape[-1] > self.context:
            raise ValueError(f"Position exceeds the {self.context}-token cache")
        if ids.min() < 0 or ids.max() >= 248320:
            raise ValueError("Token outside embedding table")
        if ids.shape[1] > 4096:
            for block in ids.split(4096, dim=1):
                result = self.step(block, start)
                start += block.shape[1]
            return result
        pages = self.reader.submit(self.ple.prepare, ids, start)
        tokens = torch.nn.functional.pad(ids.int(), (0, (-ids.shape[1]) % 256))
        hidden = torch.cat(
            [
                self.tokens.session.run_named({"ids": batch})["output"]
                for batch in tokens.split(256, dim=1)
            ],
            dim=1,
        )[:, : ids.shape[1]]
        positions = self.rotary(
            hidden, torch.arange(start, start + ids.shape[1]).view(1, 1, -1)
        )
        hidden = hidden.repeat(1, 1, 4)
        for i, (pre, attention, mid, expert) in enumerate(self.layers):
            if i == 1:
                hidden = self.ple(hidden, pages.result())
            mixed, gate = pre(hidden)
            hidden = self.inject(hidden, gate, attention(mixed, positions))
            mixed, gate = mid(hidden)
            capacity = 256 if mixed.shape[1] >= 16 else 1
            session = expert.prefill if capacity == 256 else expert.session
            value = torch.cat(
                [
                    session.run_named({"hidden": padded(batch, capacity)[None]})[
                        "output"
                    ][:, : len(batch)]
                    for batch in mixed[0].split(capacity)
                ],
                dim=1,
            )
            hidden = self.inject(hidden, gate, value)
        last = self.final.session.run_named({"x": hidden[0, -1:]})["output"]
        return self.head.session.run_named({"hidden": last[None]})["output"].long()


@torch.inference_mode()
def generate(runtime, prompt, limit):
    if not prompt.strip() or limit < 1:
        raise ValueError("Expected a prompt and a positive generation limit")
    tokenizer = runtime.tokenizer
    ids = tokenizer.apply_chat_template(
        [{"role": "user", "content": prompt}],
        add_generation_prompt=True,
        enable_thinking=False,
        return_tensors="pt",
        return_dict=False,
    )
    if not isinstance(ids, torch.Tensor):
        raise TypeError("Tokenizer did not return a tensor")
    length = ids.shape[-1] + limit
    if length > runtime.context:
        raise ValueError(f"Prompt and generation exceed {runtime.context} tokens")
    for _, attention, _, _ in runtime.layers:
        attention.reset(length)
    start = 0
    tokens = []
    for _ in range(limit):
        token = runtime.step(ids, start)
        start += ids.shape[1]
        if token.item() in (tokenizer.eos_token_id, runtime.eos):
            break
        tokens.append(int(token.item()))
        ids = token
    return tokenizer.decode(tokens, skip_special_tokens=True)


if __name__ == "__main__":
    import argparse
    import os

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--context",
        type=int,
        choices=(4096, 262144),
        default=4096,
        help="Compiled cache capacity including output tokens",
    )
    parser.add_argument("--max-tokens", type=int, default=128)
    parser.add_argument(
        "--resident-int8",
        action="store_true",
        help="Load approximate 8-bit n-gram rows at startup (20 GiB host RAM, may change replies)",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--lines",
        action="store_true",
        help="Keep weights loaded for independent prompts, one per stdin line",
    )
    source.add_argument("prompt", nargs="?", help="Text prompt (default: stdin)")
    args = parser.parse_args()
    # Native HAL diagnostics go directly to file descriptor 1.
    with os.fdopen(os.dup(1), "w") as output:
        os.dup2(2, 1)
        if args.max_tokens < 1:
            parser.error("--max-tokens must be positive")
        prompts = (
            sys.stdin
            if args.lines
            else [args.prompt if args.prompt is not None else sys.stdin.read()]
        )
        runtime = None
        for prompt in prompts:
            if not prompt.strip():
                if args.lines:
                    continue
                parser.error("expected a prompt")
            if runtime is None:
                runtime = Runtime(
                    Path(__file__).resolve().parent,
                    resident_int8=args.resident_int8,
                    context=args.context,
                )
            print(generate(runtime, prompt, args.max_tokens), file=output, flush=True)
