"""Run with the exporter environment: python3 -m unittest discover -s linux/qwen4."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import torch
from prepare import components, write_manifest
from run import GramRows, NativeAttention, NativeIndex, NativePLE, ResidentRows, Runtime
from safetensors.torch import save_file


class HybridExport(unittest.TestCase):
    def test_attention_cache_and_sparse_mask(self):
        layer = NativeAttention.__new__(NativeAttention)
        torch.nn.Module.__init__(layer)
        session = MagicMock()
        layer.session = session
        token = torch.ones(1, 1, 8)
        session.output.return_value = token
        indexer = MagicMock()
        indexer.masks.return_value = torch.arange(1, 513)[None]
        layer.indexer = indexer
        layer.reset(2048)
        layer(token, (token, token))
        indexer.masks.assert_not_called()
        mask = dict(call.args for call in session.set_input.call_args_list)["mask"]
        self.assertEqual(mask.eq(0).sum().item(), 1)
        layer.reset(2053)
        layer.position = 2052
        layer(token, (token, token))
        mask = dict(call.args for call in session.set_input.call_args_list)["mask"]
        self.assertEqual(mask.eq(0).sum().item(), 2049)
        self.assertTrue(mask[..., :4].lt(0).all())
        self.assertTrue(mask[..., 4:2053].eq(0).all())
        self.assertTrue(mask[..., 2053:].lt(0).all())
        layer.reset(5)
        self.assertEqual(layer.position, 0)

        self.assertEqual(session.reset_caches.call_count, 3)

    def test_partial_prefill_then_decode(self):
        layer = NativeAttention.__new__(NativeAttention)
        torch.nn.Module.__init__(layer)
        layer.session, layer.prefill, layer.indexer = (
            MagicMock(),
            MagicMock(),
            MagicMock(),
        )
        layer.reset(4096)
        layer.position = 2046
        layer.indexer.masks.return_value = torch.arange(512).expand(3, 512)
        x = torch.ones(1, 5, 8)
        layer.prefill.output.return_value = torch.ones(1, 256, 8)
        self.assertEqual(layer(x, (x, x)).shape, x.shape)
        inputs = dict(call.args for call in layer.prefill.set_input.call_args_list)
        self.assertEqual(inputs["current"].item(), 5)
        self.assertEqual(
            inputs["mask"][0, 0, :5].eq(0).sum(1).tolist(), list(range(2047, 2052))
        )
        layer.session.output.return_value = x[:, :1]
        layer.indexer.masks.return_value = torch.arange(1, 513)[None]
        layer(x[:, :1], (x, x))
        self.assertEqual(
            dict(call.args for call in layer.session.set_input.call_args_list)[
                "valid"
            ].item(),
            2051,
        )

    def test_indexer_carries_partial_group_across_steps(self):
        index = NativeIndex.__new__(NativeIndex)
        project, rank = MagicMock(), MagicMock()
        index.project = project
        index.rank = rank
        project.session.run_named.return_value = {
            "gate": torch.ones(1, 1, 16, 128),
            "output": torch.zeros(1, 64, 4, 128),
        }
        rank.session.run_named.return_value = {
            "output": torch.arange(512).expand(1, 64, 512)
        }
        index.reset()
        x = torch.ones(1, 4, 8)
        self.assertEqual(len(index.masks(x[:, :3], (x[:, :3], x[:, :3]), 2048)), 3)
        self.assertEqual(len(index.masks(x[:, 3:], (x[:, 3:], x[:, 3:]), 2051)), 1)
        self.assertIsNone(index.tail)
        self.assertEqual(index.keys[0, 512].sum(), 128)
        self.assertEqual(
            rank.session.run_named.call_args.args[0]["mask"][0, 3].eq(0).sum(), 513
        )

    def test_rank_bucket_switch(self):
        index = NativeIndex.__new__(NativeIndex)
        index.project, index.rank, index.short_rank = (
            MagicMock(),
            MagicMock(),
            MagicMock(),
        )
        index.project.session.run_named.return_value = {
            "gate": torch.zeros(1, 1, 16, 128),
            "output": torch.zeros(1, 64, 4, 128),
        }
        for rank in (index.rank, index.short_rank):
            rank.session.run_named.return_value = {"output": torch.zeros(1, 64, 512)}
        index.reset(262144)
        tokens = torch.zeros(1, 4, 8)
        index.masks(tokens, (tokens, tokens), 8188)
        index.masks(tokens, (tokens, tokens), 8192)
        for rank, groups in ((index.short_rank, 2048), (index.rank, 65536)):
            rank.session.run_named.assert_called_once()
            self.assertEqual(
                rank.session.run_named.call_args.args[0]["keys"].shape[1], groups
            )

    def test_package_and_cache_limit(self):
        names = list(components())
        self.assertEqual(len(set(names)), 188)
        self.assertIn("index39", names)
        self.assertNotIn("index38", names)
        with self.assertRaisesRegex(ValueError, "4096"):
            Runtime.__new__(Runtime).step(torch.tensor([[1]]), 4096)

        self.assertIn("long/attn39", names)
        self.assertIn("long/rank", names)
        self.assertNotIn("long/attn38", names)

    def test_prefill_reaches_last_position_without_truncation(self):
        runtime = MagicMock(context=262144)
        ids = torch.arange(262144 - 3)[None] % 248320
        result = Runtime.step(runtime, ids, 3)
        calls = runtime.step.call_args_list
        self.assertEqual([c.args[1] for c in calls], list(range(3, 262144, 4096)))
        self.assertTrue(torch.equal(torch.cat([c.args[0] for c in calls], dim=1), ids))
        self.assertIs(result, runtime.step.return_value)

    def test_final_cache_group(self):
        layer = NativeAttention.__new__(NativeAttention)
        torch.nn.Module.__init__(layer)
        layer.context = 262144
        layer.position = 262140
        groups = torch.arange(65023, 65535).repeat(4, 1)
        groups[-1] += 1
        mask = layer.causal_mask(4, 4, groups)[0, 0]
        self.assertEqual(mask.eq(0).sum(1).tolist(), [2049, 2050, 2051, 2048])
        self.assertTrue(mask[-1, -2048:].eq(0).all())
        self.assertTrue(mask[0, -3:].lt(0).all())
        runtime = Runtime.__new__(Runtime)
        runtime.context = 262144
        with self.assertRaisesRegex(ValueError, "262144"):
            runtime.step(torch.tensor([[1, 2]]), 262143)

    def test_embedding_uses_numeric_shard_order(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "grams").mkdir()
            table = torch.arange(512).reshape(256, 2)
            parts = {
                f"ngram_embedding.shard_{i}.weight": part.clone()
                for i, part in enumerate(table.split(2))
            }
            save_file(parts, root / "grams" / "rows.safetensors")
            index = dict.fromkeys(parts, "rows.safetensors")
            (root / "grams.json").write_text(json.dumps(index, sort_keys=True))
            ids = torch.tensor([[255, 1, 2, 20, 0, 1]])
            for batch in (ids, ids.repeat(2, 64)):
                torch.testing.assert_close(GramRows(root)(batch), table[batch])
            index[next(iter(index))] = "../rows.safetensors"
            (root / "grams.json").write_text(json.dumps(index))
            with self.assertRaisesRegex(ValueError, "Invalid embedding path"):
                GramRows(root)

    def test_resident_embedding_error_and_memory_guard(self):
        source = MagicMock(spec=GramRows)
        table = torch.tensor([[0.0, 0.0], [-2.0, 0.35], [0.03, 0.01], [1.0, -1.0]])
        source.parts = table.chunk(2)
        with (
            patch.object(Path, "read_text", return_value="MemAvailable: 1 kB"),
            self.assertRaisesRegex(MemoryError, "resident-int8"),
        ):
            ResidentRows(source)
        with patch.object(Path, "read_text", return_value="MemAvailable: 8000000 kB"):
            rows = ResidentRows(source)
        ids = torch.tensor([[3, 1, 0, 2, 3]])
        expected = table[ids]
        error = (rows(ids) - expected).abs()
        self.assertTrue(
            (error <= expected.abs().amax(dim=-1, keepdim=True) / 254 + 1e-7).all()
        )
        self.assertEqual(rows.codes.dtype, torch.int8)

    def test_repeated_pages_are_loaded_once(self):
        ple = NativePLE.__new__(NativePLE)
        torch.nn.Module.__init__(ple)
        ple.session = MagicMock()
        ple.session.run_named.return_value = {
            "output": torch.zeros(16, 8192),
            "gate": torch.zeros(16, 8192),
        }
        ple.hashes = MagicMock(return_value=torch.arange(16).expand(1, 32, 16))
        ple.rows = MagicMock(return_value=torch.ones(16, 128))
        ple(
            torch.zeros(1, 32, 8192),
            ple.prepare(torch.zeros(1, 32, dtype=torch.long), 0),
        )
        ple.rows.assert_called_once()
        self.assertEqual(ple.rows.call_args.args[0].tolist(), list(range(16)))
        ple.session.set_input.assert_called_once()
        self.assertEqual(ple.session.run_named.call_count, 2)

    def test_partial_layer_is_not_published(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            layer = root / "layer0"
            (layer / "ports").mkdir(parents=True)
            (layer / "ports/layer0.json").write_text("{}")
            (layer / "weights.bin.json").write_text('{"binary_size": 4}')
            (layer / "weights.bin").write_bytes(b"abc")
            with self.assertRaisesRegex(ValueError, "Incomplete weights"):
                write_manifest(root)
            (layer / "weights.bin.json").write_text(
                json.dumps(
                    {"binary_size": 3, "graphs": [{"file": "layer0_graph.strip.hmm"}]}
                )
            )
            with self.assertRaisesRegex(ValueError, "Unexpected graphs"):
                write_manifest(root)
            self.assertFalse((root / "artifacts.json").exists())


if __name__ == "__main__":
    unittest.main()
