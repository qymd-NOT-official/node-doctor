#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""node-doctor 的轻量 GUI 外壳。只负责配置、进程和日志。"""

from __future__ import annotations

import json
import re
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

from node_doctor import SITE_PRESETS, Controller, find_controller, load_config
from node_doctor_jp_panel import JpPanel


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.toml"
LOG = ROOT / "node_doctor.log"
CONNECTION_LABELS = {
    "STATUS waiting": "等待代理客户端连接",
    "STATUS connected": "已连接 · 正在体检",
}
TARGET_HEADER = re.compile(r"""(?m)^[ \t]*\[\[[ \t]*(?:targets|"targets"|'targets')[ \t]*\]\][ \t]*(?:#[^\n]*)?$""")


def update_toml(text: str, values: dict, target_index: int | None = None) -> str:
    expected = tomllib.loads(text)
    if text and not text.endswith("\n"):
        text += "\n"
    if target_index is None:
        expected.update(values)
        start = 0
    else:
        expected["targets"][target_index].update(values)
        start = list(TARGET_HEADER.finditer(text))[target_index].end()
        start = text.index("\n", start) + 1 if "\n" in text[start:] else len(text)
    end = len(text)
    for possible_table in re.finditer(r"(?m)^[ \t]*\[", text[start:]):
        offset = start + possible_table.start()
        try:
            tomllib.loads(text[:offset])
        except tomllib.TOMLDecodeError:
            continue
        end = offset
        break
    section = text[start:end]
    for key, value in values.items():
        line = f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
        entry = re.search(rf"""(?m)^[ \t]*(?:{key}|"{key}"|'{key}')[ \t]*=""", section)
        if entry is None:
            section = line + section
            continue
        offset = entry.start()
        for old_line in section[offset:].splitlines(keepends=True):
            offset += len(old_line)
            try:
                tomllib.loads(section[entry.start():offset])
            except tomllib.TOMLDecodeError:
                continue
            section = section[:entry.start()] + line + section[offset:]
            break
    result = text[:start] + section + text[end:]
    if tomllib.loads(result) != expected:
        raise ValueError("这段配置的写法需要在高级设置中编辑")
    return result


class NodeDoctorGUI(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("节点医生")
        self.geometry("980x700")
        self.minsize(760, 520)
        self.configure(bg="#111827")
        self.process: subprocess.Popen[str] | None = None
        self.connection_updates: SimpleQueue[tuple[str, str]] = SimpleQueue()
        self.available_nodes: set[str] | None = None
        self.config_path = CONFIG
        self.log_path = LOG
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

        unchecked = tk.PhotoImage(master=self, width=20, height=16)
        unchecked.put("#94a3b8", to=(0, 0, 16, 16))
        unchecked.put("#111827", to=(1, 1, 15, 15))
        checked = tk.PhotoImage(master=self, width=20, height=16)
        checked.put("#2563eb", to=(0, 0, 16, 16))
        for x, y in ((3, 7), (4, 8), (5, 9), (6, 10), (7, 9), (8, 8), (9, 7), (10, 6), (11, 5), (12, 4)):
            checked.put("#ffffff", to=(x, y, x + 1, y + 2))
        self.checkbox_images = (unchecked, checked)
        style.element_create("NodeDoctor.indicator", "image", unchecked, ("selected", checked))
        layout = style.layout("TCheckbutton")
        layout[0][1]["children"][0] = ("NodeDoctor.indicator", {"side": "left"})
        style.layout("NodeDoctor.TCheckbutton", layout)
        style.configure("NodeDoctor.TCheckbutton", background="#1f2937", foreground="#e5e7eb")
        style.map("NodeDoctor.TCheckbutton", background=[("active", "#374151")])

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
        self.rules_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        self.jp_panel = JpPanel(self.tabs, self._raw_config)
        config_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        log_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        self.tabs.add(quick_frame, text="快速设置")
        self.tabs.add(self.rules_frame, text="节点名单和网站")
        self.tabs.add(self.jp_panel, text="日服深度体检")
        self.tabs.add(config_frame, text="高级设置 · TOML")
        self.tabs.add(log_frame, text="运行日志")

        self._build_quick(quick_frame)
        self._build_rules()
        self.tabs.bind("<<NotebookTabChanged>>", self._refresh_rules)
        self.tabs.bind("<<NotebookTabChanged>>", self._refresh_jp, add="+")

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
        ttk.Label(content, text="保存后，下次启动医生时使用新设置。",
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
        self.heartbeat_enabled = tk.BooleanVar()
        ttk.Checkbutton(
            content, text="监测 OpenAI 官方服务状态", variable=self.heartbeat_enabled,
            style="NodeDoctor.TCheckbutton", command=self._set_heartbeat,
        ).grid(row=6, column=0, columnspan=4, sticky="w")
        self.heartbeat_status = ttk.Label(content, text="心跳未运行", background="#1f2937", foreground="#d1d5db")
        self.heartbeat_status.grid(row=7, column=0, columnspan=4, sticky="w", pady=(4, 16))
        ttk.Button(content, text="应用快速设置", style="Accent.TButton",
                   command=self._apply_quick).grid(row=8, column=0, sticky="w")

    def _build_rules(self) -> None:
        page = self.rules_frame
        page.columnconfigure((0, 1, 2), weight=1, uniform="lists")
        page.rowconfigure(5, weight=1)
        self.target_picker = ttk.Combobox(page, state="readonly")
        self.target_picker.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=8)
        self.target_picker.bind("<<ComboboxSelected>>", self._select_target)
        ttk.Button(page, text="读取节点", command=self._fetch_nodes).grid(row=0, column=2, sticky="w", padx=10)
        sites_bar = ttk.Frame(page)
        sites_bar.grid(row=1, column=0, columnspan=3, sticky="ew", padx=10)
        ttk.Label(sites_bar, text="网站体检").pack(side="left", padx=(0, 8))
        self.site_vars = {key: tk.BooleanVar() for key in SITE_PRESETS}
        for key, (label, _) in SITE_PRESETS.items():
            ttk.Checkbutton(
                sites_bar, text=label, variable=self.site_vars[key],
                style="NodeDoctor.TCheckbutton", command=self._change_sites,
            ).pack(side="left", padx=(0, 12))
        ttk.Label(page, text="勾选的网站都要通过。取消全部勾选时，使用高级设置里的体检地址。",
                  style="Muted.TLabel").grid(row=2, column=0, columnspan=3, sticky="w", padx=10, pady=5)
        self.rules_hint = ttk.Label(page, style="Muted.TLabel")
        self.rules_hint.grid(row=3, column=0, columnspan=3, sticky="w", padx=10)
        lists = []
        for column, label in enumerate(("客户端节点", "偏好名单（从上往下试）", "黑名单")):
            ttk.Label(page, text=label).grid(row=4, column=column, sticky="w", padx=10, pady=(8, 3))
            frame = ttk.Frame(page)
            frame.grid(row=5, column=column, sticky="nsew", padx=10)
            nodes = tk.Listbox(frame, height=5, width=14, exportselection=False, bg="#111827",
                               fg="#e5e7eb", selectbackground="#2563eb", font=("Segoe UI", 10))
            scroll = ttk.Scrollbar(frame, orient="vertical", command=nodes.yview)
            horizontal = ttk.Scrollbar(frame, orient="horizontal", command=nodes.xview)
            nodes.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(0, weight=1)
            nodes.grid(row=0, column=0, sticky="nsew")
            scroll.grid(row=0, column=1, sticky="ns")
            horizontal.grid(row=1, column=0, sticky="ew")
            lists.append(nodes)
        self.nodes, self.preferred_nodes, self.blocked_nodes = lists
        buttons = (
            (("加偏好", lambda: self._edit_list("preference", "add")),
             ("加黑名单", lambda: self._edit_list("blacklist", "add"))),
            (("上移", lambda: self._edit_list("preference", -1)),
             ("下移", lambda: self._edit_list("preference", 1)),
             ("移除", lambda: self._edit_list("preference", "remove"))),
            (("移除", lambda: self._edit_list("blacklist", "remove")),),
        )
        for column, actions in enumerate(buttons):
            bar = ttk.Frame(page)
            bar.grid(row=6, column=column, sticky="w", padx=10, pady=8)
            for label, command in actions:
                ttk.Button(bar, text=label, command=command, width=5).pack(side="left", padx=(0, 3))

    def _refresh_rules(self, _event=None) -> None:
        if self.tabs.select() != str(self.rules_frame):
            return
        selected = self.target_picker.current()
        try:
            targets = self._raw_config().get("targets", [])
        except tomllib.TOMLDecodeError:
            targets = []
        self.target_picker.configure(values=[
            f"{index + 1}. {target.get('name', target['group'])} · {target['group']}"
            for index, target in enumerate(targets) if "group" in target
        ])
        if len(self.target_picker["values"]) == len(targets) and targets:
            self.target_picker.current(min(max(selected, 0), len(targets) - 1))
        else:
            self.target_picker.configure(values=())
            self.target_picker.set("")
        self._select_target()

    def _raw_config(self):
        return tomllib.loads(self.editor.get("1.0", "end-1c"))

    def _refresh_jp(self, _event=None):
        if self.tabs.select() == str(self.jp_panel):
            self.jp_panel.refresh_groups()

    def _select_target(self, _event=None) -> None:
        self.available_nodes = None
        self.nodes.delete(0, "end")
        self._show_target()

    def _show_target(self) -> None:
        index = self.target_picker.current()
        target = self._raw_config()["targets"][index] if index >= 0 else {}
        for key, var in self.site_vars.items():
            var.set(key in target.get("sites", []))
        missing = 0
        for key, nodes in (("preference", self.preferred_nodes), ("blacklist", self.blocked_nodes)):
            nodes.delete(0, "end")
            for name in target.get(key, []):
                unmatched = self.available_nodes is not None and name not in self.available_nodes
                nodes.insert("end", f"【未匹配】{name}" if unmatched else name)
                if unmatched:
                    nodes.itemconfigure("end", foreground="#fbbf24")
                    missing += 1
        hint = "改完点「保存配置」，下次启动医生时生效。"
        if missing:
            hint = f"{missing} 项在客户端当前名单里找不到。{hint}"
        self.rules_hint.configure(text=hint)

    def _update_editor(self, values: dict, index: int | None = None) -> bool:
        try:
            text = update_toml(self.editor.get("1.0", "end-1c"), values, index)
        except (ValueError, IndexError, KeyError) as exc:
            messagebox.showerror("配置无效", str(exc))
            return False
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        return True

    def _set_heartbeat(self) -> None:
        if not self._update_editor({"openai_heartbeat": self.heartbeat_enabled.get()}):
            self._sync_quick_from_editor()

    def _change_sites(self) -> None:
        index = self.target_picker.current()
        if index >= 0:
            sites = [key for key, var in self.site_vars.items() if var.get()]
            self._update_editor({"sites": sites}, index)
        self._show_target()

    def _edit_list(self, key: str, action: str | int) -> None:
        index = self.target_picker.current()
        if index < 0:
            return
        nodes = self.preferred_nodes if key == "preference" else self.blocked_nodes
        target = self._raw_config()["targets"][index]
        entries = list(target.get(key, []))
        source = self.nodes if action == "add" else nodes
        if not source.curselection():
            return
        selected = source.curselection()[0]
        other_key = "blacklist" if key == "preference" else "preference"
        values = {key: entries}
        if action == "add":
            name = source.get(selected)
            if name not in entries:
                entries.append(name)
            selected = entries.index(name)
            other = target.get(other_key, [])
            if name in other:
                values[other_key] = [entry for entry in other if entry != name]
        elif action == "remove":
            entries.pop(selected)
            selected = min(selected, len(entries) - 1)
        else:
            next_index = selected + action
            if not 0 <= next_index < len(entries):
                return
            entries[selected], entries[next_index] = entries[next_index], entries[selected]
            selected = next_index
        if self._update_editor(values, index):
            self._show_target()
            if selected >= 0:
                nodes.selection_set(selected)
                nodes.see(selected)

    def _apply_quick(self) -> None:
        values = {}
        for key, var in self.quick_vars.items():
            value = var.get().strip()
            if not value.isdigit():
                messagebox.showerror("设置无效", f"{key} 需要填写数字")
                return
            values[key] = int(value)
        if self._update_editor(values):
            self._save_config()

    def _fetch_nodes(self) -> None:
        index = self.target_picker.current()
        if index < 0:
            messagebox.showinfo("需要策略组", "先在高级设置中配置体检目标")
            return
        try:
            raw = self._raw_config()
            group = raw["targets"][index]["group"]
            controller = find_controller([Controller(api=c["api"], proxy=c["proxy"]) for c in raw.get("controllers", [])])
            if controller is None:
                messagebox.showinfo("等待代理客户端", "先打开樱花猫或已配置的代理客户端，再读取节点。")
                return
            url = controller.api.rstrip("/") + "/proxies/" + urllib.parse.quote(group, safe="")
            with urllib.request.urlopen(url, timeout=3) as response:
                data = json.loads(response.read())
            names = data["all"]
            if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
                raise ValueError("客户端返回的节点列表无效")
        except Exception as exc:
            messagebox.showerror("读取失败", f"无法读取控制口节点列表。\n{exc}")
            return
        self.nodes.delete(0, "end")
        self.nodes.insert("end", *names)
        self.available_nodes = set(names)
        self._show_target()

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
        self.heartbeat_enabled.set(raw.get("openai_heartbeat", False))

    def _choose_config(self) -> None:
        selected = filedialog.askopenfilename(title="选择 TOML 配置", initialdir=ROOT,
                                              filetypes=[("TOML 配置", "*.toml"), ("所有文件", "*.*")])
        if not selected:
            return
        self.config_path = Path(selected)
        self.path_label.configure(text=str(self.config_path))
        self.editor.delete("1.0", "end")
        self._load_config()
        self._refresh_rules()
        self._refresh_jp()

    def _save_config(self) -> bool:
        try:
            text = self.editor.get("1.0", "end-1c")
            tomllib.loads(text)
            self.config_path.write_text(text, encoding="utf-8")
        except (OSError, ValueError) as exc:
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
        try:
            config = load_config(self.config_path)
            if not config.controllers or not config.targets:
                raise ValueError("请在高级设置中配置控制口和体检目标")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            messagebox.showerror("启动失败", str(exc))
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
        self.log_path = config.log_path
        self.heartbeat_status.configure(text="正在查询官方状态" if config.openai_heartbeat else "心跳未启用")
        self.status.configure(text="正在连接代理客户端")

    @staticmethod
    def _read_connection_status(process: subprocess.Popen[str], updates: SimpleQueue[tuple[str, str]]) -> None:
        assert process.stdout is not None
        with process.stdout as output:
            for line in output:
                line = line.rstrip()
                label = CONNECTION_LABELS.get(line)
                if label:
                    updates.put(("connection", label))
                elif line.startswith("HEARTBEAT "):
                    updates.put(("heartbeat", line.removeprefix("HEARTBEAT ")))

    def _stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
        self.status.configure(text="已停止")
        self.heartbeat_status.configure(text="心跳未运行")

    def _poll(self) -> None:
        if self.process:
            if self.process.poll() is not None:
                self.process = None
                self.status.configure(text="已退出")
                self.heartbeat_status.configure(text="心跳未运行")
            else:
                try:
                    while True:
                        kind, label = self.connection_updates.get_nowait()
                        widget = self.status if kind == "connection" else self.heartbeat_status
                        widget.configure(text=label)
                except Empty:
                    pass
        if self.log_path.exists():
            try:
                lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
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
