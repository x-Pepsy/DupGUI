from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Sequence

from .model import DuplicateGroup


OpKind = Literal["move", "delete", "hardlink_replace"]


@dataclass(frozen=True)
class OpItem:
    kind: OpKind
    src: str
    dst: str | None = None
    kept: str | None = None
    status: Literal["planned", "done", "skipped", "error"] = "planned"
    error: str | None = None


@dataclass
class OpLog:
    created_at: str
    items: list[OpItem]

    def to_json(self) -> str:
        return json.dumps(
            {"created_at": self.created_at, "items": [asdict(i) for i in self.items]},
            ensure_ascii=False,
            indent=2,
        )


def _unique_destination(dst: Path) -> Path:
    if not dst.exists():
        return dst
    stem, suffix = dst.stem, dst.suffix
    parent = dst.parent
    for i in range(1, 10_000):
        candidate = parent / f"{stem} ({i}){suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Impossibile trovare un nome libero per: {dst}")


def plan_group_actions(groups: Sequence[DuplicateGroup], action: Literal["move", "delete", "hardlink_replace"], move_root: Path | None = None) -> OpLog:
    created_at = datetime.now().isoformat(timespec="seconds")
    items: list[OpItem] = []

    for g in groups:
        kept = str(g.kept_path) if g.kept_path else None
        for f in g.non_kept():
            if action == "move":
                if move_root is None:
                    raise ValueError("move_root richiesto per action=move")
                dst = move_root / f.path.name
                items.append(OpItem(kind="move", src=str(f.path), dst=str(dst), kept=kept))
            elif action == "delete":
                items.append(OpItem(kind="delete", src=str(f.path), kept=kept))
            elif action == "hardlink_replace":
                items.append(OpItem(kind="hardlink_replace", src=str(f.path), kept=kept))

    return OpLog(created_at=created_at, items=items)


def execute_plan(plan: OpLog) -> OpLog:
    executed: list[OpItem] = []

    for item in plan.items:
        try:
            if item.kind == "move":
                if not item.dst:
                    raise ValueError("dst mancante per move")
                src = Path(item.src)
                dst = _unique_destination(Path(item.dst))
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not src.exists():
                    executed.append(OpItem(**{**asdict(item), "status": "skipped", "error": "sorgente inesistente"}))
                    continue
                shutil.move(str(src), str(dst))
                executed.append(OpItem(**{**asdict(item), "dst": str(dst), "status": "done"}))
            elif item.kind == "delete":
                src = Path(item.src)
                if not src.exists():
                    executed.append(OpItem(**{**asdict(item), "status": "skipped", "error": "sorgente inesistente"}))
                    continue
                if os.name == "nt":
                    _trash_windows(src)
                else:
                    src.unlink()
                executed.append(OpItem(**{**asdict(item), "status": "done"}))
            elif item.kind == "hardlink_replace":
                src = Path(item.src)
                if not src.exists():
                    executed.append(OpItem(**{**asdict(item), "status": "skipped", "error": "sorgente inesistente"}))
                    continue
                if not item.kept:
                    executed.append(OpItem(**{**asdict(item), "status": "skipped", "error": "kept mancante"}))
                    continue
                kept = Path(item.kept)
                if not kept.exists():
                    executed.append(OpItem(**{**asdict(item), "status": "skipped", "error": "kept inesistente"}))
                    continue
                if os.path.splitdrive(str(src))[0].lower() != os.path.splitdrive(str(kept))[0].lower():
                    executed.append(OpItem(**{**asdict(item), "status": "skipped", "error": "disco differente"}))
                    continue

                tmp = src.with_name(f".__dupgui_tmp__{src.name}")
                try:
                    shutil.move(str(src), str(tmp))
                    os.link(str(kept), str(src))
                    tmp.unlink(missing_ok=True)
                except Exception:
                    if not src.exists() and tmp.exists():
                        shutil.move(str(tmp), str(src))
                    raise
                executed.append(OpItem(**{**asdict(item), "status": "done"}))
            else:
                executed.append(OpItem(**{**asdict(item), "status": "skipped", "error": "kind sconosciuto"}))
        except Exception as e:
            executed.append(OpItem(**{**asdict(item), "status": "error", "error": str(e)}))

    return OpLog(created_at=plan.created_at, items=executed)


def _trash_windows(path: Path) -> None:
    import ctypes
    from ctypes import wintypes

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", wintypes.LPVOID),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    p_from = str(path) + "\0\0"
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = p_from
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    ret = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if ret != 0 or bool(op.fAnyOperationsAborted):
        raise OSError(ret, f"Impossibile spostare nel Cestino: {path}")


def write_log(plan: OpLog, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    name = f"dupgui-ops-{plan.created_at.replace(':', '').replace('-', '')}.json"
    path = directory / name
    path.write_text(plan.to_json(), encoding="utf-8")
    return path


def load_log(path: Path) -> OpLog:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = [OpItem(**i) for i in data.get("items", [])]
    return OpLog(created_at=data.get("created_at", ""), items=items)


def undo_move_log(log: OpLog) -> OpLog:
    undone: list[OpItem] = []
    for item in log.items:
        if item.kind != "move" or item.status != "done" or not item.dst:
            undone.append(item)
            continue
        try:
            src = Path(item.src)
            dst = Path(item.dst)
            if not dst.exists():
                undone.append(OpItem(**{**asdict(item), "status": "skipped", "error": "destinazione inesistente"}))
                continue
            if src.exists():
                undone.append(OpItem(**{**asdict(item), "status": "skipped", "error": "sorgente già esistente"}))
                continue
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            undone.append(OpItem(**{**asdict(item), "status": "done"}))
        except Exception as e:
            undone.append(OpItem(**{**asdict(item), "status": "error", "error": str(e)}))

    return OpLog(created_at=datetime.now().isoformat(timespec="seconds"), items=undone)
