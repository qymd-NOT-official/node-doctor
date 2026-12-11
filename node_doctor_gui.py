#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""node-doctor 的轻量 GUI 外壳。只负责配置、进程和日志。"""

from __future__ import annotations

import json
import subprocess
import sys
import tkinter as tk
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from tkinter import filedialog, messagebox, ttk


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.toml"
LOG = ROOT / "node_doctor.log"
CONNECTION_LABELS = {
    "STATUS waiting": "等待代理客户端连接",
    "STATUS connected": "已连接 · 正在体检",
}


class NodeDoctorGUI(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("节点医生")
        self.geometry("980x700")
        self.minsize(760, 520)
        self.configure(bg="#111827")
        self.process: subprocess.Popen[str] | None = None
        self.connection_updates: SimpleQueue[str] = SimpleQueue()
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
        bar.pack(fill="x", padx=24)
        ttk.Button(bar, text="打开配置", command=self._choose_config).pack(side="left")
        ttk.Button(bar, text="保存配置", style="Accent.TButton", command=self._save_config).pack(side="left", padx=8)
        ttk.Button(bar, text="启动医生", style="Accent.TButton", command=self._start).pack(side="left", padx=(20, 8))
        ttk.Button(bar, text="停止医生", style="Danger.TButton", command=self._stop).pack(side="left")
        self.path_label = ttk.Label(bar, text=str(CONFIG), style="Muted.TLabel")
        self.path_label.pack(side="right")
        hint = ttk.Label(self, style="Muted.TLabel",
                         text="樱花猫手动选线后，体检通过就继续使用。体检失败时，节点医生可能自动换线。")
        hint.pack(fill="x", padx=24, pady=(4, 8))

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=24, pady=(0, 24))
        quick_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        config_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        log_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        self.tabs.add(quick_frame, text="快速设置")
        self.tabs.add(config_frame, text="高级设置 · TOML")
        self.tabs.add(log_frame, text="运行日志")

        self._build_quick(quick_frame)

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

    def _build_quick(self, parent: ttk.Frame) -> None:
        content = ttk.Frame(parent, style="Card.TFrame")
        content.pack(fill="both", expand=True, padx=28, pady=16)
        ttk.Label(content, text="常用设置", font=("Segoe UI", 16, "bold"),
                  background="#1f2937", foreground="#f9fafb").grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(content, text="节点名单和多目标规则请在高级设置里编辑。节点选择器会直接读取客户端返回的原名。",
                  background="#1f2937", foreground="#9ca3af").grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 12))
        self.quick_vars = {}
        fields = [("体检间隔（秒）", "check_every", 20), ("全灭重试（秒）", "dead_retry", 60),
                  ("体检超时（秒）", "probe_timeout", 6), ("延迟上限（毫秒）", "delay_limit", 4000)]
        for index, (label, key, default) in enumerate(fields):
            row, col = 2 + index // 2, (index % 2) * 2
            ttk.Label(content, text=label, background="#1f2937", foreground="#d1d5db").grid(row=row, column=col, sticky="w", pady=7)
            var = tk.StringVar(value=str(default))
            self.quick_vars[key] = var
            ttk.Entry(content, textvariable=var, width=14).grid(row=row, column=col + 1, sticky="w", padx=(12, 32), pady=7)

        ttk.Separator(content).grid(row=5, column=0, columnspan=4, sticky="ew", pady=10)
        ttk.Label(content, text="节点读取助手", font=("Segoe UI", 13, "bold"),
                  background="#1f2937", foreground="#f9fafb").grid(row=6, column=0, columnspan=2, sticky="w")
        ttk.Label(content, text="策略组", background="#1f2937", foreground="#d1d5db").grid(row=7, column=0, sticky="w", pady=(12, 6))
        self.group_var = tk.StringVar()
        ttk.Entry(content, textvariable=self.group_var, width=28).grid(row=7, column=1, sticky="w", padx=12, pady=(12, 6))
        ttk.Button(content, text="读取节点列表", command=self._fetch_nodes).grid(row=7, column=2, sticky="w", pady=(12, 6))
        self.nodes = tk.Listbox(content, height=8, width=52, bg="#111827", fg="#e5e7eb",
                                selectbackground="#2563eb", relief="flat", font=("Segoe UI", 10))
        self.nodes.grid(row=8, column=0, columnspan=3, sticky="nsew", pady=(4, 8))
        content.rowconfigure(8, weight=1)
        content.columnconfigure(3, weight=1)
        ttk.Button(content, text="应用快速设置", style="Accent.TButton", command=self._apply_quick).grid(row=9, column=0, sticky="w")

    def _apply_quick(self) -> None:
        text = self.editor.get("1.0", "end-1c")
        for key, var in self.quick_vars.items():
            value = var.get().strip()
            if not value.isdigit():
                messagebox.showerror("设置无效", f"{key} 需要填写数字")
                return
            import re
            text, count = re.subn(rf"(?m)^{key}\s*=.*$", f"{key} = {value}", text, count=1)
            if not count:
                text = f"{key} = {value}\\n" + text
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self._save_config()

    def _fetch_nodes(self) -> None:
        group = self.group_var.get().strip()
        if not group:
            messagebox.showinfo("需要策略组", "先填写控制口里的策略组名称")
            return
        try:
            raw = tomllib.loads(self.editor.get("1.0", "end-1c"))
            controller = raw.get("controllers", [])[0]
            url = controller["api"].rstrip("/") + "/proxies/" + urllib.parse.quote(group, safe="")
            with urllib.request.urlopen(url, timeout=3) as response:
                data = json.loads(response.read())
            names = data.get("all", [])
        except Exception as exc:
            messagebox.showerror("读取失败", f"无法读取控制口节点列表。\n{exc}")
            return
        self.nodes.delete(0, "end")
        for name in names:
            self.nodes.insert("end", name)

    def _load_config(self) -> None:
        if not self.config_path.exists():
            example = ROOT / "config.example.toml"
            if example.exists():
                self.editor.insert("1.0", example.read_text(encoding="utf-8"))
                self._sync_quick_from_editor()
            return
        self.editor.insert("1.0", self.config_path.read_text(encoding="utf-8"))
        self._sync_quick_from_editor()

    def _sync_quick_from_editor(self) -> None:
        try:
            raw = tomllib.loads(self.editor.get("1.0", "end-1c"))
        except tomllib.TOMLDecodeError:
            return
        for key, var in self.quick_vars.items():
            if key in raw:
                var.set(str(raw[key]))
        targets = raw.get("targets", [])
        if targets:
            self.group_var.set(str(targets[0].get("group", "")))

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
        if self.process is None:
            self.status.configure(text="配置已保存")
        return True

    def _start(self) -> None:
        if self.process and self.process.poll() is None:
            return
        if not self._save_config():
            return
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        executable = str(pythonw if pythonw.exists() else sys.executable)
        try:
            self.process = subprocess.Popen(
                [executable, str(ROOT / "node_doctor.py"), "-c", str(self.config_path), "--report-status"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            messagebox.showerror("启动失败", str(exc))
            return
        self.connection_updates = SimpleQueue()
        Thread(target=self._read_connection_status, args=(self.process, self.connection_updates), daemon=True).start()
        self.status.configure(text="正在连接代理客户端")

    @staticmethod
    def _read_connection_status(process: subprocess.Popen[str], updates: SimpleQueue[str]) -> None:
        assert process.stdout is not None
        with process.stdout as output:
            for line in output:
                label = CONNECTION_LABELS.get(line.rstrip())
                if label:
                    updates.put(label)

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
        if self.process:
            if self.process.poll() is not None:
                self.process = None
                self.status.configure(text="已退出")
            else:
                try:
                    while True:
                        self.status.configure(text=self.connection_updates.get_nowait())
                except Empty:
                    pass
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
