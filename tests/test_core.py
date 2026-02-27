import os
import tempfile
import unittest
from pathlib import Path

from dupgui.core import DuplicateFinder
from dupgui.model import RootSpec, ScanConfig


class TestDuplicateFinder(unittest.TestCase):
    def test_finds_duplicates_across_two_roots(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            p1 = Path(d1) / "a.bin"
            p2 = Path(d2) / "b.bin"
            p3 = Path(d2) / "c.bin"
            payload = b"hello world" * 1000
            p1.write_bytes(payload)
            p2.write_bytes(payload)
            p3.write_bytes(b"different")

            cfg = ScanConfig(
                roots=[
                    RootSpec(path=Path(d1), label="r1", priority=0),
                    RootSpec(path=Path(d2), label="r2", priority=1),
                ],
                include_subfolders=True,
                min_size_bytes=1,
                hash_algo="sha256",
            )
            res = DuplicateFinder().find(cfg)
            self.assertEqual(res.scanned_files, 3)
            self.assertEqual(len(res.groups), 1)
            group = res.groups[0]
            self.assertEqual(len(group.files), 2)
            self.assertEqual({f.path.name for f in group.files}, {"a.bin", "b.bin"})

    def test_min_size_filters(self):
        with tempfile.TemporaryDirectory() as d:
            p1 = Path(d) / "a.txt"
            p2 = Path(d) / "b.txt"
            p1.write_text("x", encoding="utf-8")
            p2.write_text("x", encoding="utf-8")

            cfg = ScanConfig(
                roots=[RootSpec(path=Path(d), label="r", priority=0)],
                include_subfolders=True,
                min_size_bytes=10,
            )
            res = DuplicateFinder().find(cfg)
            self.assertEqual(res.scanned_files, 0)
            self.assertEqual(len(res.groups), 0)

    def test_extension_filter(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            p1 = Path(d1) / "a.JPG"
            p2 = Path(d2) / "b.jpg"
            p3 = Path(d2) / "c.png"
            payload = b"same" * 1000
            p1.write_bytes(payload)
            p2.write_bytes(payload)
            p3.write_bytes(payload)

            cfg = ScanConfig(
                roots=[
                    RootSpec(path=Path(d1), label="r1", priority=0),
                    RootSpec(path=Path(d2), label="r2", priority=1),
                ],
                include_subfolders=True,
                min_size_bytes=1,
                include_extensions=("jpg",),
                hash_algo="sha256",
            )
            res = DuplicateFinder().find(cfg)
            self.assertEqual(res.scanned_files, 2)
            self.assertEqual(len(res.groups), 1)
            self.assertEqual({f.path.name for f in res.groups[0].files}, {"a.JPG", "b.jpg"})

    def test_cross_roots_only_filters_intra_root_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            p1 = Path(d) / "a.bin"
            p2 = Path(d) / "b.bin"
            payload = b"same" * 1000
            p1.write_bytes(payload)
            p2.write_bytes(payload)

            cfg = ScanConfig(
                roots=[RootSpec(path=Path(d), label="r", priority=0)],
                include_subfolders=True,
                min_size_bytes=1,
                hash_algo="sha256",
                cross_roots_only=True,
            )
            res = DuplicateFinder().find(cfg)
            self.assertEqual(res.scanned_files, 2)
            self.assertEqual(len(res.groups), 0)


if __name__ == "__main__":
    unittest.main()

