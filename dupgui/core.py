from __future__ import annotations

import hashlib
import threading
from collections import defaultdict
from pathlib import Path
from typing import DefaultDict, Iterable, Iterator

from .model import DuplicateGroup, FileEntry, FindResult, HashAlgo, ProgressFn, ScanConfig


def _iter_files(config: ScanConfig) -> Iterator[FileEntry]:
    include_exts = tuple(e.lower().lstrip(".") for e in config.include_extensions if e.strip())
    exclude_globs = tuple(g.strip() for g in config.exclude_globs if g.strip())

    for root in sorted(config.roots, key=lambda r: (r.priority, r.label.lower())):
        if root.path.is_file():
            candidates = [root.path]
            for p in candidates:
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size < config.min_size_bytes:
                    continue
                yield FileEntry(
                    path=p,
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    root_label=root.label,
                    root_priority=root.priority,
                )
            continue

        if config.include_subfolders:
            walker: Iterable[Path] = root.path.rglob("*")
        else:
            walker = root.path.glob("*")

        for p in walker:
            try:
                if not p.is_file():
                    continue
                if not config.follow_symlinks and p.is_symlink():
                    continue
                if exclude_globs and any(p.match(g) for g in exclude_globs):
                    continue
                if include_exts:
                    ext = p.suffix.lower().lstrip(".")
                    if ext not in include_exts:
                        continue
                st = p.stat()
            except OSError:
                continue

            if st.st_size < config.min_size_bytes:
                continue

            yield FileEntry(
                path=p,
                size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                root_label=root.label,
                root_priority=root.priority,
            )


def _new_hasher(algo: HashAlgo):
    if algo == "blake2b":
        return hashlib.blake2b()
    if algo == "sha256":
        return hashlib.sha256()
    if algo == "md5":
        return hashlib.md5()
    return hashlib.blake2b()


def _read_quick_hash(path: Path, size: int, block_size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    try:
        with path.open("rb") as f:
            head = f.read(block_size)
            h.update(head)
            if size > block_size * 2:
                f.seek(max(0, size - block_size))
                tail = f.read(block_size)
                h.update(tail)
            else:
                rest = f.read()
                h.update(rest)
        return h.hexdigest()
    except OSError:
        return ""


def _read_full_hash(path: Path, algo: HashAlgo, chunk_size: int) -> str:
    h = _new_hasher(algo)
    try:
        with path.open("rb") as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


class DuplicateFinder:
    def find(self, config: ScanConfig, progress: ProgressFn | None = None, cancel: threading.Event | None = None) -> FindResult:
        progress = progress or (lambda _stage, _cur, _tot, _msg: None)
        cancel = cancel or threading.Event()

        errors: list[str] = []
        all_files: list[FileEntry] = []
        scanned_bytes = 0

        progress("scan", 0, 0, "Scansione file…")
        for i, f in enumerate(_iter_files(config), start=1):
            if cancel.is_set():
                return FindResult(groups=[], scanned_files=len(all_files), scanned_bytes=scanned_bytes, errors=errors)
            all_files.append(f)
            scanned_bytes += f.size
            if i % 500 == 0:
                progress("scan", i, 0, f"Scansionati {i} file…")

        progress("group_size", 0, len(all_files), "Raggruppamento per dimensione…")
        by_size: DefaultDict[int, list[FileEntry]] = defaultdict(list)
        for i, f in enumerate(all_files, start=1):
            if cancel.is_set():
                return FindResult(groups=[], scanned_files=len(all_files), scanned_bytes=scanned_bytes, errors=errors)
            by_size[f.size].append(f)
            if i % 1000 == 0:
                progress("group_size", i, len(all_files), "Raggruppamento per dimensione…")

        size_candidates = [files for size, files in by_size.items() if size > 0 and len(files) > 1]
        total_candidates = sum(len(g) for g in size_candidates)
        progress("quick_hash", 0, total_candidates, "Hash rapido…")

        by_quick: DefaultDict[tuple[int, str], list[FileEntry]] = defaultdict(list)
        done = 0
        for files in size_candidates:
            size = files[0].size
            for f in files:
                if cancel.is_set():
                    return FindResult(groups=[], scanned_files=len(all_files), scanned_bytes=scanned_bytes, errors=errors)
                q = _read_quick_hash(f.path, size, config.quick_hash_block_size)
                if not q:
                    errors.append(f"Errore hash rapido: {f.path}")
                    done += 1
                    continue
                by_quick[(size, q)].append(f)
                done += 1
                if done % 200 == 0:
                    progress("quick_hash", done, total_candidates, "Hash rapido…")

        quick_candidates = [files for _k, files in by_quick.items() if len(files) > 1]
        total_quick = sum(len(g) for g in quick_candidates)
        progress("full_hash", 0, total_quick, "Hash completo…")

        by_full: DefaultDict[tuple[int, str], list[FileEntry]] = defaultdict(list)
        done = 0
        for files in quick_candidates:
            size = files[0].size
            for f in files:
                if cancel.is_set():
                    return FindResult(groups=[], scanned_files=len(all_files), scanned_bytes=scanned_bytes, errors=errors)
                d = _read_full_hash(f.path, config.hash_algo, config.io_chunk_size)
                if not d:
                    errors.append(f"Errore hash completo: {f.path}")
                    done += 1
                    continue
                by_full[(size, d)].append(f)
                done += 1
                if done % 100 == 0:
                    progress("full_hash", done, total_quick, "Hash completo…")

        groups: list[DuplicateGroup] = []
        for (_size, digest), files in by_full.items():
            if len(files) <= 1:
                continue
            files_sorted = sorted(files, key=lambda f: (f.root_priority, f.root_label.lower(), str(f.path).lower()))
            groups.append(DuplicateGroup(digest=digest, files=files_sorted))

        if config.cross_roots_only:
            groups = [g for g in groups if len({f.root_label for f in g.files}) > 1]

        groups.sort(key=lambda g: (-len(g.files), -g.files[0].size, g.digest))
        return FindResult(groups=groups, scanned_files=len(all_files), scanned_bytes=scanned_bytes, errors=errors)
