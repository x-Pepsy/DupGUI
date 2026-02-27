from __future__ import annotations

import csv
import json
import os
import queue
import subprocess
import threading
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import cast
from tkinter import END, BOTH, LEFT, RIGHT, VERTICAL, W, X, Y, filedialog, messagebox, ttk
import tkinter as tk

from .core import DuplicateFinder
from .i18n import I18n, Lang, Settings, load_settings, save_settings
from .model import DuplicateGroup, HashAlgo, KeepRule, RootSpec, ScanConfig
from .ops import execute_plan, load_log, plan_group_actions, undo_move_log, write_log


def _human_size(num_bytes: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    n = float(num_bytes)
    for u in units:
        if n < 1024 or u == units[-1]:
            if u == "B":
                return f"{int(n)} {u}"
            return f"{n:.2f} {u}"
        n /= 1024
    return f"{num_bytes} B"


def _list_windows_drives() -> list[str]:
    drives: list[str] = []
    for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        p = Path(f"{c}:\\")
        if p.exists():
            drives.append(str(p))
    return drives


class DupGUIApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.minsize(1100, 700)

        self._settings: Settings = load_settings()
        self._i18n = I18n(self._settings.language)
        self._language_var = tk.StringVar(value=self._settings.language)
        self.title(self._i18n.t("app_title"))

        self._finder = DuplicateFinder()
        self._cancel = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._events: queue.Queue[tuple[str, object]] = queue.Queue()

        self._groups: list[DuplicateGroup] = []
        self._groups_view: list[DuplicateGroup] = []
        self._group_by_iid: dict[str, DuplicateGroup] = {}
        self._selected_group: DuplicateGroup | None = None

        self._roots: list[RootSpec] = []

        self._keep_rule_var = tk.StringVar(value="prefer_root_order")
        self._hash_algo_var = tk.StringVar(value="blake2b")
        self._include_subfolders_var = tk.BooleanVar(value=True)
        self._follow_symlinks_var = tk.BooleanVar(value=False)
        self._cross_roots_only_var = tk.BooleanVar(value=False)
        self._min_size_kb_var = tk.StringVar(value="1")
        self._exts_var = tk.StringVar(value="")
        self._exclude_var = tk.StringVar(value="")
        self._group_filter_var = tk.StringVar(value="")
        self._group_filter_after_id: str | None = None

        self._outer: ttk.Frame | None = None
        self._rebuild_ui()
        self.after(100, self._poll_events)

    def _rebuild_ui(self) -> None:
        if self._outer is not None:
            self._outer.destroy()
            self._outer = None
        self._build_menu()
        self._build_layout()
        self._normalize_roots()
        self._render_roots_list()
        self._render_groups()
        if self._selected_group:
            self._render_files(self._selected_group)
        self._set_status(self._i18n.t("status_ready"))

    def _normalize_roots(self) -> None:
        self._roots = sorted(self._roots, key=lambda r: r.priority)
        self._roots = [replace(r, priority=i) for i, r in enumerate(self._roots)]

    def _render_roots_list(self) -> None:
        self._roots_list.delete(0, END)
        for r in self._roots:
            self._roots_list.insert(END, r.label)

    def _on_language_change(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            messagebox.showinfo("DupGUI", self._i18n.t("msg_scan_running"))
            self._language_var.set(self._i18n.language)
            return
        lang = cast(Lang, self._language_var.get())
        if lang not in ("it", "en", "es", "fr", "zh"):
            lang = "it"
        self._i18n.set_language(lang)
        self._settings = Settings(language=lang)
        save_settings(self._settings)
        self.title(self._i18n.t("app_title"))
        self._rebuild_ui()

    def _build_menu(self) -> None:
        menu = tk.Menu(self)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label=self._i18n.t("menu_export_report"), command=self._export_report)
        file_menu.add_command(label=self._i18n.t("menu_export_report_json"), command=self._export_report_json)
        file_menu.add_separator()
        file_menu.add_command(label=self._i18n.t("menu_undo_move"), command=self._undo_from_log)
        file_menu.add_separator()
        file_menu.add_command(label=self._i18n.t("menu_exit"), command=self.destroy)
        menu.add_cascade(label=self._i18n.t("menu_file"), menu=file_menu)

        settings_menu = tk.Menu(menu, tearoff=False)
        language_menu = tk.Menu(settings_menu, tearoff=False)
        language_menu.add_radiobutton(
            label=self._i18n.t("lang_it"),
            value="it",
            variable=self._language_var,
            command=self._on_language_change,
        )
        language_menu.add_radiobutton(
            label=self._i18n.t("lang_en"),
            value="en",
            variable=self._language_var,
            command=self._on_language_change,
        )
        language_menu.add_radiobutton(
            label=self._i18n.t("lang_es"),
            value="es",
            variable=self._language_var,
            command=self._on_language_change,
        )
        language_menu.add_radiobutton(
            label=self._i18n.t("lang_fr"),
            value="fr",
            variable=self._language_var,
            command=self._on_language_change,
        )
        language_menu.add_radiobutton(
            label=self._i18n.t("lang_zh"),
            value="zh",
            variable=self._language_var,
            command=self._on_language_change,
        )
        settings_menu.add_cascade(label=self._i18n.t("settings_language"), menu=language_menu)
        menu.add_cascade(label=self._i18n.t("menu_settings"), menu=settings_menu)

        self.config(menu=menu)

    def _build_layout(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill=BOTH, expand=True)
        self._outer = outer

        top = ttk.Frame(outer)
        top.pack(fill=X)

        roots_box = ttk.Labelframe(top, text=self._i18n.t("sources"), padding=10)
        roots_box.pack(side=LEFT, fill=X, expand=True)

        self._roots_list = tk.Listbox(roots_box, height=4)
        self._roots_list.pack(side=LEFT, fill=BOTH, expand=True)

        roots_btns = ttk.Frame(roots_box)
        roots_btns.pack(side=RIGHT, fill=Y)
        ttk.Button(roots_btns, text=self._i18n.t("add_folder"), command=self._add_folder).pack(fill=X, pady=(0, 6))
        ttk.Button(roots_btns, text=self._i18n.t("add_drive"), command=self._add_drive).pack(fill=X, pady=(0, 6))
        ttk.Button(roots_btns, text=self._i18n.t("remove"), command=self._remove_root).pack(fill=X)
        ttk.Button(roots_btns, text=self._i18n.t("move_up"), command=lambda: self._move_root(-1)).pack(fill=X, pady=(6, 0))
        ttk.Button(roots_btns, text=self._i18n.t("move_down"), command=lambda: self._move_root(1)).pack(fill=X, pady=(6, 0))

        opts = ttk.Labelframe(top, text=self._i18n.t("options"), padding=10)
        opts.pack(side=RIGHT, fill=X)

        ttk.Checkbutton(opts, text=self._i18n.t("include_subfolders"), variable=self._include_subfolders_var).grid(row=0, column=0, sticky=W)
        ttk.Checkbutton(opts, text=self._i18n.t("follow_symlinks"), variable=self._follow_symlinks_var).grid(row=1, column=0, sticky=W)
        ttk.Checkbutton(opts, text=self._i18n.t("cross_roots_only"), variable=self._cross_roots_only_var).grid(row=3, column=0, sticky=W)

        ttk.Label(opts, text=self._i18n.t("min_size_kb")).grid(row=0, column=1, padx=(12, 4), sticky=W)
        ttk.Entry(opts, textvariable=self._min_size_kb_var, width=10).grid(row=0, column=2, sticky=W)

        ttk.Label(opts, text=self._i18n.t("extensions_hint")).grid(row=1, column=1, padx=(12, 4), sticky=W)
        ttk.Entry(opts, textvariable=self._exts_var, width=22).grid(row=1, column=2, sticky=W)

        ttk.Label(opts, text=self._i18n.t("exclude_glob")).grid(row=2, column=1, padx=(12, 4), sticky=W)
        ttk.Entry(opts, textvariable=self._exclude_var, width=18).grid(row=2, column=2, sticky=W)

        ttk.Label(opts, text=self._i18n.t("hash")).grid(row=2, column=0, sticky=W)
        ttk.Combobox(opts, textvariable=self._hash_algo_var, values=["blake2b", "sha256", "md5"], width=12, state="readonly").grid(
            row=2, column=0, padx=(42, 0), sticky=W
        )

        actions = ttk.Frame(outer)
        actions.pack(fill=X, pady=(10, 10))
        ttk.Label(actions, text=self._i18n.t("keep_rule")).pack(side=LEFT)
        ttk.Combobox(
            actions,
            textvariable=self._keep_rule_var,
            values=["prefer_root_order", "oldest_mtime", "newest_mtime", "shortest_path"],
            width=20,
            state="readonly",
        ).pack(side=LEFT, padx=(6, 16))

        ttk.Button(actions, text=self._i18n.t("start_scan"), command=self._start_scan).pack(side=LEFT)
        ttk.Button(actions, text=self._i18n.t("cancel"), command=self._cancel_scan).pack(side=LEFT, padx=(8, 0))

        ttk.Button(actions, text=self._i18n.t("auto_keep"), command=self._apply_keep_rule).pack(side=RIGHT)
        ttk.Button(actions, text=self._i18n.t("hardlink_duplicates"), command=self._hardlink_duplicates).pack(side=RIGHT, padx=(8, 0))
        ttk.Button(actions, text=self._i18n.t("delete_duplicates"), command=self._delete_duplicates).pack(side=RIGHT, padx=(8, 0))
        ttk.Button(actions, text=self._i18n.t("quarantine_duplicates"), command=self._quarantine_duplicates).pack(side=RIGHT, padx=(8, 0))

        mid = ttk.Panedwindow(outer, orient=tk.HORIZONTAL)
        mid.pack(fill=BOTH, expand=True)

        left = ttk.Frame(mid, padding=6)
        right = ttk.Frame(mid, padding=6)
        mid.add(left, weight=2)
        mid.add(right, weight=3)

        groups_box = ttk.Labelframe(left, text=self._i18n.t("groups_title"), padding=6)
        groups_box.pack(fill=BOTH, expand=True)

        groups_filter = ttk.Frame(groups_box)
        groups_filter.pack(fill=X, pady=(0, 6))
        ttk.Label(groups_filter, text=self._i18n.t("group_filter")).pack(side=LEFT)
        ttk.Entry(groups_filter, textvariable=self._group_filter_var).pack(side=LEFT, fill=X, expand=True, padx=(6, 0))
        self._group_filter_var.trace_add("write", lambda *_: self._schedule_group_filter())

        self._groups_tree = ttk.Treeview(
            groups_box,
            columns=("count", "size", "dup_size", "kept"),
            show="headings",
            selectmode="browse",
        )
        self._groups_tree.heading("count", text=self._i18n.t("col_n"))
        self._groups_tree.heading("size", text=self._i18n.t("col_size"))
        self._groups_tree.heading("dup_size", text=self._i18n.t("col_dup_size"))
        self._groups_tree.heading("kept", text=self._i18n.t("col_keep"))
        self._groups_tree.column("count", width=60, anchor=W, stretch=False)
        self._groups_tree.column("size", width=120, anchor=W, stretch=False)
        self._groups_tree.column("dup_size", width=120, anchor=W, stretch=False)
        self._groups_tree.column("kept", width=400, anchor=W)
        self._groups_tree.pack(side=LEFT, fill=BOTH, expand=True)

        groups_scroll = ttk.Scrollbar(groups_box, orient=VERTICAL, command=self._groups_tree.yview)
        self._groups_tree.configure(yscrollcommand=groups_scroll.set)
        groups_scroll.pack(side=RIGHT, fill=Y)

        self._groups_tree.bind("<<TreeviewSelect>>", lambda _e: self._on_group_selected())

        files_box = ttk.Labelframe(right, text=self._i18n.t("files_title"), padding=6)
        files_box.pack(fill=BOTH, expand=True)

        self._files_tree = ttk.Treeview(
            files_box,
            columns=("keep", "root", "size", "mtime", "path"),
            show="headings",
            selectmode="browse",
        )
        self._files_tree.heading("keep", text=self._i18n.t("col_keep"))
        self._files_tree.heading("root", text=self._i18n.t("col_root"))
        self._files_tree.heading("size", text=self._i18n.t("col_size"))
        self._files_tree.heading("mtime", text=self._i18n.t("col_mtime"))
        self._files_tree.heading("path", text=self._i18n.t("col_path"))
        self._files_tree.column("keep", width=70, anchor=W, stretch=False)
        self._files_tree.column("root", width=120, anchor=W, stretch=False)
        self._files_tree.column("size", width=110, anchor=W, stretch=False)
        self._files_tree.column("mtime", width=170, anchor=W, stretch=False)
        self._files_tree.column("path", width=650, anchor=W)
        self._files_tree.pack(side=LEFT, fill=BOTH, expand=True)

        files_scroll = ttk.Scrollbar(files_box, orient=VERTICAL, command=self._files_tree.yview)
        self._files_tree.configure(yscrollcommand=files_scroll.set)
        files_scroll.pack(side=RIGHT, fill=Y)

        self._files_tree.bind("<Double-1>", lambda _e: self._toggle_keep_for_selected_file())
        self._files_tree.bind("<Button-3>", self._on_files_right_click)

        self._files_ctx = tk.Menu(self, tearoff=False)
        self._files_ctx.add_command(label=self._i18n.t("ctx_open_file"), command=self._open_selected_file)
        self._files_ctx.add_command(label=self._i18n.t("ctx_open_folder"), command=self._open_selected_file_folder)

        bottom = ttk.Frame(outer)
        bottom.pack(fill=X, pady=(10, 0))
        self._progress = ttk.Progressbar(bottom, orient=tk.HORIZONTAL, mode="determinate")
        self._progress.pack(side=LEFT, fill=X, expand=True)
        self._status = ttk.Label(bottom, text=self._i18n.t("status_ready"), anchor=W)
        self._status.pack(side=RIGHT, padx=(10, 0))

    def _add_folder(self) -> None:
        p = filedialog.askdirectory(title=self._i18n.t("dlg_select_folder"))
        if not p:
            return
        path = Path(p)
        label = str(path)
        self._roots.append(RootSpec(path=path, label=label, priority=len(self._roots)))
        self._normalize_roots()
        self._render_roots_list()

    def _add_drive(self) -> None:
        drives = _list_windows_drives()
        if not drives:
            messagebox.showerror("DupGUI", self._i18n.t("msg_no_drive_found"))
            return

        dlg = tk.Toplevel(self)
        dlg.title(self._i18n.t("dlg_select_drive"))
        dlg.transient(self)
        dlg.grab_set()
        ttk.Label(dlg, text=self._i18n.t("lbl_drive")).pack(padx=10, pady=(10, 4), anchor=W)
        var = tk.StringVar(value=drives[0])
        cmb = ttk.Combobox(dlg, textvariable=var, values=drives, state="readonly", width=30)
        cmb.pack(padx=10, pady=(0, 10), fill=X)

        def ok():
            dlg.destroy()
            path = Path(var.get())
            label = str(path)
            self._roots.append(RootSpec(path=path, label=label, priority=len(self._roots)))
            self._normalize_roots()
            self._render_roots_list()

        btns = ttk.Frame(dlg)
        btns.pack(padx=10, pady=(0, 10), fill=X)
        ttk.Button(btns, text=self._i18n.t("ok"), command=ok).pack(side=LEFT)
        ttk.Button(btns, text=self._i18n.t("cancel"), command=dlg.destroy).pack(side=RIGHT)

    def _remove_root(self) -> None:
        sel = list(self._roots_list.curselection())
        if not sel:
            return
        idx = sel[0]
        del self._roots[idx]
        self._normalize_roots()
        self._render_roots_list()

    def _move_root(self, delta: int) -> None:
        sel = list(self._roots_list.curselection())
        if not sel:
            return
        idx = sel[0]
        new_idx = idx + delta
        if new_idx < 0 or new_idx >= len(self._roots):
            return
        self._roots[idx], self._roots[new_idx] = self._roots[new_idx], self._roots[idx]
        self._roots = [replace(r, priority=i) for i, r in enumerate(self._roots)]
        self._render_roots_list()
        self._roots_list.selection_set(new_idx)

    def _start_scan(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            messagebox.showinfo("DupGUI", self._i18n.t("msg_scan_running"))
            return
        if not self._roots:
            messagebox.showerror("DupGUI", self._i18n.t("msg_add_source"))
            return

        try:
            min_kb = int(self._min_size_kb_var.get().strip() or "1")
        except ValueError:
            messagebox.showerror("DupGUI", self._i18n.t("msg_min_size_invalid"))
            return

        exts_raw = self._exts_var.get().strip()
        if exts_raw:
            for sep in [";", " ", "\t", "\n", "\r"]:
                exts_raw = exts_raw.replace(sep, ",")
            exts_list: list[str] = []
            for e in (p.strip() for p in exts_raw.split(",")):
                if not e:
                    continue
                ext = e.lower().lstrip(".")
                if ext and ext not in exts_list:
                    exts_list.append(ext)
            include_exts = tuple(exts_list)
        else:
            include_exts = ()
        exclude_globs = tuple(e.strip() for e in self._exclude_var.get().split(";") if e.strip())

        config = ScanConfig(
            roots=list(self._roots),
            include_subfolders=bool(self._include_subfolders_var.get()),
            follow_symlinks=bool(self._follow_symlinks_var.get()),
            cross_roots_only=bool(self._cross_roots_only_var.get()),
            min_size_bytes=max(1, min_kb * 1024),
            include_extensions=include_exts,
            exclude_globs=exclude_globs,
            hash_algo=cast(HashAlgo, self._hash_algo_var.get()),
        )

        self._cancel = threading.Event()
        self._set_status(self._i18n.t("status_scan_started"))
        self._progress.configure(value=0, maximum=100, mode="indeterminate")
        self._progress.start(10)
        self._groups_tree.delete(*self._groups_tree.get_children())
        self._files_tree.delete(*self._files_tree.get_children())
        self._groups = []
        self._groups_view = []
        self._group_by_iid = {}
        self._selected_group = None

        def progress(stage: str, cur: int, tot: int, msg: str) -> None:
            self._events.put(("progress", (stage, cur, tot, msg)))

        def worker() -> None:
            result = self._finder.find(config, progress=progress, cancel=self._cancel)
            self._events.put(("result", result))

        self._worker_thread = threading.Thread(target=worker, daemon=True)
        self._worker_thread.start()

    def _cancel_scan(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            self._cancel.set()
            self._set_status(self._i18n.t("status_canceling"))

    def _poll_events(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "progress":
                    _stage, _cur, _, msg = payload  # type: ignore[misc]
                    stage = str(_stage)
                    cur = int(_cur)
                    if stage == "scan":
                        self._set_status(self._i18n.t("progress_scan", cur=cur))
                    elif stage == "group_size":
                        self._set_status(self._i18n.t("progress_group_size"))
                    elif stage == "quick_hash":
                        self._set_status(self._i18n.t("progress_quick_hash"))
                    elif stage == "full_hash":
                        self._set_status(self._i18n.t("progress_full_hash"))
                    else:
                        self._set_status(str(msg))
                elif kind == "result":
                    self._on_scan_result(payload)
        except queue.Empty:
            pass
        self.after(100, self._poll_events)

    def _on_scan_result(self, result) -> None:
        self._progress.stop()
        self._progress.configure(mode="determinate", value=0, maximum=100)

        self._groups = list(result.groups)
        self._apply_keep_rule()
        self._apply_group_filter()

        errors_part = self._i18n.t("errors_part", errors=len(result.errors)) if result.errors else ""
        recoverable_bytes = sum(g.duplicates_size for g in self._groups)
        recoverable_part = self._i18n.t("recoverable_part", size=_human_size(recoverable_bytes)) if recoverable_bytes else ""
        msg = self._i18n.t(
            "status_found_groups",
            groups=len(self._groups),
            files=result.scanned_files,
            recoverable_part=recoverable_part,
            errors_part=errors_part,
        )
        self._set_status(msg)

        if result.errors:
            messagebox.showwarning("DupGUI", self._i18n.t("warn_partial_errors"))

    def _root_order(self) -> list[str]:
        return [r.label for r in sorted(self._roots, key=lambda r: r.priority)]

    def _apply_keep_rule(self) -> None:
        rule: KeepRule = self._keep_rule_var.get()  # type: ignore[assignment]
        order = self._root_order()
        for g in self._groups:
            g.choose_kept(rule, root_order=order)
        self._render_groups()
        if self._selected_group:
            self._render_files(self._selected_group)

    def _schedule_group_filter(self) -> None:
        if self._group_filter_after_id is not None:
            self.after_cancel(self._group_filter_after_id)
        self._group_filter_after_id = self.after(200, self._apply_group_filter)

    def _apply_group_filter(self) -> None:
        self._group_filter_after_id = None
        q = self._group_filter_var.get().strip().lower()
        if not q:
            self._groups_view = list(self._groups)
        else:
            filtered: list[DuplicateGroup] = []
            for g in self._groups:
                if q in g.digest.lower():
                    filtered.append(g)
                    continue
                if any(q in str(f.path).lower() for f in g.files):
                    filtered.append(g)
            self._groups_view = filtered
        self._selected_group = None
        self._files_tree.delete(*self._files_tree.get_children())
        self._render_groups()

    def _render_groups(self) -> None:
        self._groups_tree.delete(*self._groups_tree.get_children())
        self._group_by_iid = {}
        if not self._groups_view:
            self._groups_view = list(self._groups)
        for g in self._groups_view:
            kept = str(g.kept_path) if g.kept_path else ""
            size = g.files[0].size if g.files else 0
            iid = g.digest
            self._group_by_iid[iid] = g
            self._groups_tree.insert("", END, iid=iid, values=(len(g.files), _human_size(size), _human_size(g.duplicates_size), kept))

    def _on_group_selected(self) -> None:
        sel = self._groups_tree.selection()
        if not sel:
            return
        iid = sel[0]
        g = self._group_by_iid.get(iid)
        if g is None:
            return
        self._selected_group = g
        self._render_files(g)

    def _render_files(self, group: DuplicateGroup) -> None:
        self._files_tree.delete(*self._files_tree.get_children())
        kept = group.kept_path
        for i, f in enumerate(group.files, start=1):
            keep_mark = self._i18n.t("keep_yes") if kept and f.path == kept else ""
            self._files_tree.insert(
                "",
                END,
                iid=str(i),
                values=(keep_mark, f.root_label, _human_size(f.size), f.mtime.strftime("%Y-%m-%d %H:%M:%S"), str(f.path)),
            )

    def _toggle_keep_for_selected_file(self) -> None:
        if not self._selected_group:
            return
        sel = self._files_tree.selection()
        if not sel:
            return
        idx = int(sel[0]) - 1
        if idx < 0 or idx >= len(self._selected_group.files):
            return
        path = self._selected_group.files[idx].path
        self._selected_group.set_kept(path)
        self._render_groups()
        self._render_files(self._selected_group)

    def _on_files_right_click(self, event) -> None:
        row = self._files_tree.identify_row(event.y)
        if row:
            self._files_tree.selection_set(row)
        try:
            self._files_ctx.tk_popup(event.x_root, event.y_root)
        finally:
            self._files_ctx.grab_release()

    def _selected_file_path(self) -> Path | None:
        if not self._selected_group:
            return None
        sel = self._files_tree.selection()
        if not sel:
            return None
        try:
            idx = int(sel[0]) - 1
        except ValueError:
            return None
        if idx < 0 or idx >= len(self._selected_group.files):
            return None
        return self._selected_group.files[idx].path

    def _open_selected_file(self) -> None:
        p = self._selected_file_path()
        if p is None:
            messagebox.showinfo("DupGUI", self._i18n.t("msg_no_file_selected"))
            return
        try:
            if os.name == "nt":
                os.startfile(str(p))
            else:
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.run([opener, str(p)], check=False)
        except Exception as e:
            messagebox.showerror("DupGUI", self._i18n.t("msg_open_failed", error=str(e)))

    def _open_selected_file_folder(self) -> None:
        p = self._selected_file_path()
        if p is None:
            messagebox.showinfo("DupGUI", self._i18n.t("msg_no_file_selected"))
            return
        try:
            if os.name == "nt":
                subprocess.run(["explorer", "/select,", str(p)], check=False)
            else:
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.run([opener, str(p.parent)], check=False)
        except Exception as e:
            messagebox.showerror("DupGUI", self._i18n.t("msg_open_failed", error=str(e)))

    def _selected_groups_for_action(self) -> list[DuplicateGroup]:
        return [g for g in self._groups if g.kept_path and len(g.files) > 1]

    def _quarantine_duplicates(self) -> None:
        groups = self._selected_groups_for_action()
        if not groups:
            messagebox.showinfo("DupGUI", self._i18n.t("msg_no_ready_groups"))
            return
        base = filedialog.askdirectory(title=self._i18n.t("dlg_select_quarantine"))
        if not base:
            return
        dest = Path(base) / f"DupGUI_Quarantine_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        plan = plan_group_actions(groups, action="move", move_root=dest)
        file_count = sum(1 for _g in groups for _f in _g.non_kept())
        total_bytes = sum(f.size for g in groups for f in g.non_kept())
        if not messagebox.askyesno("DupGUI", self._i18n.t("dlg_quarantine_confirm", files=file_count, size=_human_size(total_bytes), dest=dest)):
            return
        executed = execute_plan(plan)
        log_path = write_log(executed, dest)
        self._set_status(self._i18n.t("msg_quarantine_done", log=log_path))
        messagebox.showinfo("DupGUI", self._i18n.t("msg_quarantine_done", log=log_path))

    def _delete_duplicates(self) -> None:
        groups = self._selected_groups_for_action()
        if not groups:
            messagebox.showinfo("DupGUI", self._i18n.t("msg_no_ready_groups"))
            return
        file_count = sum(1 for _g in groups for _f in _g.non_kept())
        total_bytes = sum(f.size for g in groups for f in g.non_kept())
        if not messagebox.askyesno("DupGUI", self._i18n.t("dlg_delete_confirm", files=file_count, size=_human_size(total_bytes))):
            return
        plan = plan_group_actions(groups, action="delete")
        executed = execute_plan(plan)
        log_dir = Path.cwd()
        log_path = write_log(executed, log_dir)
        self._set_status(self._i18n.t("msg_delete_done", log=log_path))
        messagebox.showinfo("DupGUI", self._i18n.t("msg_delete_done", log=log_path))

    def _hardlink_duplicates(self) -> None:
        groups = self._selected_groups_for_action()
        if not groups:
            messagebox.showinfo("DupGUI", self._i18n.t("msg_no_ready_groups"))
            return
        file_count = sum(1 for _g in groups for _f in _g.non_kept())
        total_bytes = sum(f.size for g in groups for f in g.non_kept())
        if not messagebox.askyesno("DupGUI", self._i18n.t("dlg_hardlink_confirm", files=file_count, size=_human_size(total_bytes))):
            return
        plan = plan_group_actions(groups, action="hardlink_replace")
        executed = execute_plan(plan)
        log_dir = Path.cwd()
        log_path = write_log(executed, log_dir)
        self._set_status(self._i18n.t("msg_hardlink_done", log=log_path))
        messagebox.showinfo("DupGUI", self._i18n.t("msg_hardlink_done", log=log_path))

    def _export_report(self) -> None:
        if not self._groups:
            messagebox.showinfo("DupGUI", self._i18n.t("msg_no_results_export"))
            return
        p = filedialog.asksaveasfilename(
            title=self._i18n.t("dlg_export_csv"),
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
        )
        if not p:
            return
        path = Path(p)
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["group_index", "group_digest", "group_file_count", "file_size", "duplicates_size", "kept_path", "keep", "root", "path", "mtime"])
            for group_index, g in enumerate(self._groups, start=1):
                kept = g.kept_path
                size = g.files[0].size if g.files else 0
                for fe in g.files:
                    w.writerow(
                        [
                            group_index,
                            g.digest,
                            len(g.files),
                            size,
                            g.duplicates_size,
                            str(g.kept_path) if g.kept_path else "",
                            self._i18n.t("keep_yes") if kept and fe.path == kept else "",
                            fe.root_label,
                            str(fe.path),
                            fe.mtime.isoformat(),
                        ]
                    )
        self._set_status(self._i18n.t("status_exported", path=path))

    def _export_report_json(self) -> None:
        if not self._groups:
            messagebox.showinfo("DupGUI", self._i18n.t("msg_no_results_export"))
            return
        p = filedialog.asksaveasfilename(
            title=self._i18n.t("dlg_export_json"),
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
        )
        if not p:
            return
        path = Path(p)
        payload = {
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "groups": [
                {
                    "digest": g.digest,
                    "file_size": g.files[0].size if g.files else 0,
                    "duplicates_size": g.duplicates_size,
                    "kept_path": str(g.kept_path) if g.kept_path else None,
                    "files": [
                        {
                            "path": str(f.path),
                            "root": f.root_label,
                            "size": f.size,
                            "mtime": f.mtime.isoformat(),
                            "keep": bool(g.kept_path and f.path == g.kept_path),
                        }
                        for f in g.files
                    ],
                }
                for g in self._groups
            ],
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self._set_status(self._i18n.t("status_exported", path=path))

    def _undo_from_log(self) -> None:
        p = filedialog.askopenfilename(title=self._i18n.t("dlg_select_log"), filetypes=[("JSON", "*.json")])
        if not p:
            return
        log = load_log(Path(p))
        undone = undo_move_log(log)
        log_path = write_log(undone, Path(p).parent)
        self._set_status(self._i18n.t("msg_undo_done", log=log_path))
        messagebox.showinfo("DupGUI", self._i18n.t("msg_undo_done", log=log_path))

    def _set_status(self, text: str) -> None:
        self._status.configure(text=text)


def run() -> None:
    app = DupGUIApp()
    app.mainloop()
