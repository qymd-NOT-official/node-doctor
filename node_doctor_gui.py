#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""node-doctor 的轻量 GUI 外壳。只负责配置、进程和日志。"""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.toml"
LOG = ROOT / "node_doctor.log"


class NodeDoctorGUI(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("节点医生")
        self.geometry("980x700")
        self.minsize(760, 520)
        self.configure(bg="#111827")
        self.process: subprocess.Popen[str] | None = None
        self.config_path = CONFIG
        self._build_style()
        self._build_ui()
        self._load_config()
        self.after(500, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _build_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background="#111827")
        style.configure("Card.TFrame", background="#1f2937")
        style.configure("TLabel", background="#111827", foreground="#e5e7eb", font=("Segoe UI", 10))
        style.configure("Title.TLabel", background="#111827", foreground="#f9fafb", font=("Segoe UI", 22, "bold"))
        style.configure("Muted.TLabel", background="#111827", foreground="#9ca3af", font=("Segoe UI", 9))
        style.configure("TButton", padding=(12, 7), font=("Segoe UI", 10))
        style.configure("Accent.TButton", background="#2563eb", foreground="white")
        style.map("Accent.TButton", background=[("active", "#3b82f6")])
        style.configure("Danger.TButton", background="#991b1b", foreground="white")
        style.configure("TNotebook", background="#111827", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(16, 8), background="#1f2937", foreground="#d1d5db")

    def _build_ui(self) -> None:
        header = ttk.Frame(self)
        header.pack(fill="x", padx=24, pady=(22, 10))
        ttk.Label(header, text="节点医生", style="Title.TLabel").pack(side="left")
        self.status = ttk.Label(header, text="未运行", style="Muted.TLabel")
        self.status.pack(side="right", pady=8)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=24, pady=(0, 12))
        ttk.Button(bar, text="打开配置", command=self._choose_config).pack(side="left")
        ttk.Button(bar, text="保存配置", style="Accent.TButton", command=self._save_config).pack(side="left", padx=8)
        ttk.Button(bar, text="启动医生", style="Accent.TButton", command=self._start).pack(side="left", padx=(20, 8))
        ttk.Button(bar, text="停止医生", style="Danger.TButton", command=self._stop).pack(side="left")
        self.path_label = ttk.Label(bar, text=str(CONFIG), style="Muted.TLabel")
        self.path_label.pack(side="right")

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=24, pady=(0, 24))
        config_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        log_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        self.tabs.add(config_frame, text="配置")
        self.tabs.add(log_frame, text="运行日志")

        self.editor = tk.Text(config_frame, wrap="none", undo=True, bg="#111827", fg="#e5e7eb",
                              insertbackground="white", selectbackground="#2563eb", relief="flat",
                              padx=16, pady=14, font=("Cascadia Mono", 10))
        yscroll = ttk.Scrollbar(config_frame, orient="vertical", command=self.editor.yview)
        xscroll = ttk.Scrollbar(config_frame, orient="horizontal", command=self.editor.xview)
        self.editor.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.editor.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        config_frame.rowconfigure(0, weight=1)
        config_frame.columnconfigure(0, weight=1)

        self.log_view = tk.Text(log_frame, wrap="none", state="disabled", bg="#0b1220", fg="#d1fae5",
                                relief="flat", padx=16, pady=14, font=("Cascadia Mono", 10))
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_view.yview)
        self.log_view.configure(yscrollcommand=log_scroll.set)
        self.log_view.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

    def _load_config(self) -> None:
        if not self.config_path.exists():
            example = ROOT / "config.example.toml"
            if example.exists():
                self.editor.insert("1.0", example.read_text(encoding="utf-8"))
            return
        self.editor.insert("1.0", self.config_path.read_text(encoding="utf-8"))

    def _choose_config(self) -> None:
        selected = filedialog.askopenfilename(title="选择 TOML 配置", initialdir=ROOT,
                                              filetypes=[("TOML 配置", "*.toml"), ("所有文件", "*.*")])
        if not selected:
            return
        self.config_path = Path(selected)
        self.path_label.configure(text=str(self.config_path))
        self.editor.delete("1.0", "end")
        self._load_config()

    def _save_config(self) -> bool:
        try:
            self.config_path.write_text(self.editor.get("1.0", "end-1c"), encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("保存失败", str(exc))
            return False
        self.status.configure(text="配置已保存")
        return True

    def _start(self) -> None:
        if self.process and self.process.poll() is None:
            self.status.configure(text="正在运行")
            return
        if not self._save_config():
            return
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        executable = str(pythonw if pythonw.exists() else sys.executable)
        try:
            self.process = subprocess.Popen([executable, str(ROOT / "node_doctor.py"), "-c", str(self.config_path)],
                                            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            messagebox.showerror("启动失败", str(exc))
            return
        self.status.configure(text="运行中")

    def _stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
        self.status.configure(text="已停止")

    def _poll(self) -> None:
        if self.process and self.process.poll() is not None:
            self.process = None
            self.status.configure(text="已退出")
        if LOG.exists():
            try:
                lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
                self.log_view.configure(state="normal")
                self.log_view.delete("1.0", "end")
                self.log_view.insert("1.0", "\n".join(lines))
                self.log_view.see("end")
                self.log_view.configure(state="disabled")
            except OSError:
                pass
        self.after(700, self._poll)

    def _close(self) -> None:
        self._stop()
        self.destroy()


if __name__ == "__main__":
    NodeDoctorGUI().mainloop()
