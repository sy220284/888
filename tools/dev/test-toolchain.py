"""Offline packaging/consumption tests without fetching dependencies."""
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import toolchain as tc


class ToolchainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.artifacts = self.root / "downloads"
        self.payload = self.root / "payload"
        self.payload.mkdir()
        (self.payload / "file").write_text("fixture")
        self.compat = patch.object(tc, "identity", return_value="a" * 64)
        self.compat.start()
        self.addCleanup(self.compat.stop)

    def test_profiles(self):
        self.assertEqual(tc.components("build"), ("backend", "frontend"))
        self.assertEqual(tc.components("full"), ("backend", "frontend", "mcp"))
        self.assertEqual(tc.artifact_name("mcp"), "888-toolchain-mcp-linux-x64")

    def test_install_is_repeatable_and_only_lists_missing_components(self):
        self.assertEqual(tc.missing(self.state, "build"), ["backend", "frontend"])
        artifact = tc.pack("backend", self.payload, self.artifacts)
        self.assertEqual(len(tc.needed_artifacts(self.state, "build")), 3)
        tc.install("backend", self.state, self.artifacts)
        self.assertEqual((tc.location(self.state, "backend") / "file").read_text(), "fixture")
        self.assertEqual(tc.missing(self.state, "build"), ["frontend"])
        (artifact / "payload.tar.gz").unlink()
        tc.install("backend", self.state, self.artifacts)

    def test_corrupt_or_incompatible_artifact_never_activates(self):
        artifact = tc.pack("frontend", self.payload, self.artifacts)
        with (artifact / "payload.tar.gz").open("ab") as archive:
            archive.write(b"corruption")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            tc.install("frontend", self.state, self.artifacts)
        self.assertFalse(tc.location(self.state, "frontend").exists())
        manifest = artifact / "manifest.json"
        data = json.loads(manifest.read_text())
        data["fingerprint"] = "b" * 64
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "不匹配"):
            tc.install("frontend", self.state, self.artifacts)

    def test_tar_path_escape_is_rejected(self):
        artifact = tc.pack("mcp", self.payload, self.artifacts)
        archive_path = artifact / "payload.tar.gz"
        with tarfile.open(archive_path, "w:gz") as archive:
            member = tarfile.TarInfo("../outside")
            member.size = 4
            archive.addfile(member, io.BytesIO(b"oops"))
        manifest = artifact / "manifest.json"
        data = json.loads(manifest.read_text())
        data["sha256"] = tc.digest(archive_path)
        data["size"] = archive_path.stat().st_size
        manifest.write_text(json.dumps(data))
        with self.assertRaises(tarfile.TarError):
            tc.install("mcp", self.state, self.artifacts)
        self.assertFalse((self.root / "outside").exists())
        self.assertFalse(tc.location(self.state, "mcp").exists())


if __name__ == "__main__":
    unittest.main()
