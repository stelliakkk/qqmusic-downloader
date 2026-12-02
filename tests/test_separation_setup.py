"""Regression tests for downloads and reuse in the portable inference setup."""

import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import separation_setup as setup


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Reply(io.BytesIO):
    def __init__(self, data, status=200, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}


class SetupTests(unittest.TestCase):
    def test_range_response_resumes_only_from_the_recorded_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "model.ckpt"
            partial = target.with_suffix(".ckpt.part")
            partial.write_bytes(b"first")
            with patch.object(setup, "urlopen", return_value=Reply(
                b"second", 206, {"Content-Range": "bytes 5-10/11"}
            )) as opened:
                setup.transfer("https://example.test/model", target, sha(b"firstsecond"), size=11)
                self.assertEqual(opened.call_args.args[0].get_header("Range"), "bytes=5-")
            self.assertEqual(target.read_bytes(), b"firstsecond")
            self.assertFalse(partial.exists())

    def test_server_can_restart_and_wrong_hash_does_not_replace_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "model.ckpt"
            target.with_suffix(".ckpt.part").write_bytes(b"first")
            with patch.object(setup, "urlopen", side_effect=lambda *_, **__: Reply(b"fresh data")):
                setup.transfer("https://example.test/model", target, sha(b"fresh data"), size=10)
            self.assertEqual(target.read_bytes(), b"fresh data")
            with patch.object(setup, "urlopen", side_effect=lambda *_, **__: Reply(b"wrong data")), \
                    patch.object(setup.time, "sleep"):
                with self.assertRaisesRegex(OSError, "下载失败"):
                    setup.transfer("https://example.test/model", target, sha(b"new data!!"), size=10)
            self.assertEqual(target.read_bytes(), b"fresh data")

    def test_import_reuses_a_complete_folder_without_http(self):
        model, config = b"model", b"config"
        assets = {"deux": (("deux", "example/model", "pinned", "", "weight.ckpt",
                            len(model), sha(model), "config.yaml", sha(config)),)}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "original" / "deux"
            output = root / "new"
            source.mkdir(parents=True)
            (source / "weight.ckpt").write_bytes(model)
            (source / "config.yaml").write_bytes(config)
            with patch.object(setup, "MODELS", assets), patch.object(setup, "urlopen") as http:
                setup.install_models(output, "deux", setup.model_imports("deux", source.parent))
                http.assert_not_called()
            self.assertTrue((output / "deux.ready").is_file())
            self.assertEqual((output / "models/deux/weight.ckpt").read_bytes(), model)
            self.assertEqual((source / "weight.ckpt").read_bytes(), model)

    def test_corrupt_import_is_rejected_before_installation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "becruily_deux.ckpt").write_bytes(b"incorrect")
            with self.assertRaisesRegex(ValueError, "becruily_deux.ckpt"):
                setup.model_imports("deux", root)


if __name__ == "__main__":
    unittest.main()
