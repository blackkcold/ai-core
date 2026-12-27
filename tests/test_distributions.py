import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ci.distributions import checksums, digest, names, verify, version


class DistributionChecks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.ver = version()
        self.sha = "a" * 40
        self.files = names(self.ver)
        for name in self.files[:2]:
            (self.folder / name).write_bytes(b"fixture")
        (self.folder / "BUILD.json").write_text(json.dumps({
            "version": self.ver, "commit": self.sha}))
        self.seal()
        self.expected = digest(self.folder)

    def seal(self):
        (self.folder / "SHA256SUMS").write_bytes(checksums(self.folder, self.ver).encode())

    def test_exact_files_and_commit(self):
        verify(self.folder, self.ver, self.sha, self.expected)
        with self.assertRaisesRegex(ValueError, "revision"):
            verify(self.folder, self.ver, "b" * 40)
        with self.assertRaisesRegex(ValueError, "missing"):
            verify(self.folder, "0.0.1", self.sha)
        (self.folder / "extra.whl").touch()
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            verify(self.folder, self.ver, self.sha)

    def test_modified_package_and_rewritten_checksum(self):
        (self.folder / self.files[0]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verify(self.folder, self.ver, self.sha)
        self.seal()
        with self.assertRaisesRegex(ValueError, "build job"):
            verify(self.folder, self.ver, self.sha, self.expected)

    def test_missing_source(self):
        (self.folder / self.files[1]).unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            verify(self.folder, self.ver, self.sha)
