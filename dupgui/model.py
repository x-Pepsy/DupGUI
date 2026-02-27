from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal, Sequence


HashAlgo = Literal["blake2b", "sha256", "md5"]
KeepRule = Literal["prefer_root_order", "oldest_mtime", "newest_mtime", "shortest_path"]


@dataclass(frozen=True)
class RootSpec:
    path: Path
    label: str
    priority: int


@dataclass(frozen=True)
class ScanConfig:
    roots: Sequence[RootSpec]
    include_subfolders: bool = True
    follow_symlinks: bool = False
    cross_roots_only: bool = False
    min_size_bytes: int = 1
    include_extensions: tuple[str, ...] = ()
    exclude_globs: tuple[str, ...] = ()
    hash_algo: HashAlgo = "blake2b"
    quick_hash_block_size: int = 1024 * 1024
    io_chunk_size: int = 1024 * 1024


@dataclass(frozen=True)
class FileEntry:
    path: Path
    size: int
    mtime_ns: int
    root_label: str
    root_priority: int

    @property
    def mtime(self) -> datetime:
        return datetime.fromtimestamp(self.mtime_ns / 1_000_000_000)


@dataclass
class DuplicateGroup:
    digest: str
    files: list[FileEntry] = field(default_factory=list)
    kept_path: Path | None = None

    @property
    def total_size(self) -> int:
        if not self.files:
            return 0
        return self.files[0].size * len(self.files)

    @property
    def duplicates_size(self) -> int:
        if len(self.files) <= 1:
            return 0
        return self.files[0].size * (len(self.files) - 1)

    def choose_kept(self, rule: KeepRule, root_order: Sequence[str]) -> None:
        if not self.files:
            self.kept_path = None
            return

        if rule == "prefer_root_order":
            order_index = {label: i for i, label in enumerate(root_order)}

            def key(f: FileEntry) -> tuple[int, int, str]:
                return (order_index.get(f.root_label, 10_000), f.root_priority, str(f.path).lower())

            kept = min(self.files, key=key)
        elif rule == "oldest_mtime":
            kept = min(self.files, key=lambda f: (f.mtime_ns, str(f.path).lower()))
        elif rule == "newest_mtime":
            kept = max(self.files, key=lambda f: (f.mtime_ns, str(f.path).lower()))
        elif rule == "shortest_path":
            kept = min(self.files, key=lambda f: (len(str(f.path)), str(f.path).lower()))
        else:
            kept = self.files[0]

        self.kept_path = kept.path

    def set_kept(self, path: Path) -> None:
        self.kept_path = path

    def non_kept(self) -> list[FileEntry]:
        if self.kept_path is None:
            return list(self.files)
        return [f for f in self.files if f.path != self.kept_path]


ProgressFn = Callable[[str, int, int, str], None]


@dataclass
class FindResult:
    groups: list[DuplicateGroup]
    scanned_files: int
    scanned_bytes: int
    errors: list[str] = field(default_factory=list)

