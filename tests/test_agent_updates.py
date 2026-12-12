import unittest

from pack.agent_updates import PIN, replacements


class UpdateTest(unittest.TestCase):
    def test_architectures_move_together(self):
        url = "https://github.com/example/tool/releases/download/v1.0.0/tool-1.0.0-"
        pins = list(PIN.finditer("\n".join(
            f"tool|1.0.0|binary|{url}{arch}|" + "a" * 64 for arch in ("amd64", "arm64")
        )))
        assets = [{"browser_download_url": url.replace("1.0.0", "1.1.0") + arch,
                   "size": 12, "digest": "sha256:" + "b" * 64} for arch in ("amd64", "arm64")]
        release = {"tag_name": "v1.1.0", "assets": assets, "draft": False, "prerelease": False}
        changes, metadata = replacements(pins, release)
        self.assertEqual(metadata, ("1.1.0", 12))
        self.assertEqual(len(changes), 2)
        self.assertTrue(all("1.0.0" not in row and row.endswith("b" * 64) for row in changes.values()))
        assets[1]["digest"] = ""
        with self.assertRaises(ValueError):
            replacements(pins, release)
        assets.pop()
        with self.assertRaises(ValueError):
            replacements(pins, release)
