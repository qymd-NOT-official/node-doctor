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
from tkinter import filedialog, messagebox, simpledialog, ttk

from node_doctor import SITE_PRESETS, Controller, check_sites, find_controller, load_config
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
        self.configure(bg="#ece9d8")
        self.saved_text = None
        self.process: subprocess.Popen[str] | None = None
        self.connection_updates: SimpleQueue[tuple[str, str]] = SimpleQueue()
        self.available_nodes: set[str] | None = None
        self.config_path = CONFIG
        self.log_path = LOG
        self._build_style()
        self._build_ui()
        self._load_config()
        self.editor.bind("<<Modified>>", self._modified)
        self.bind("<Control-s>", lambda _: (self._save_config(), "break")[1])
        for var in self.quick_vars.values():
            var.trace_add("write", lambda *_: self._modified())
        self._modified()
        self.after(500, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _build_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        paper = "#ece9d8"
        style.configure(".", background=paper, foreground="#172740", font="TkDefaultFont")
        style.configure("Muted.TLabel", foreground="#46536a")
        style.configure("TButton", padding=(9, 4), background="#f6f4e9",
                        borderwidth=2, relief="raised", lightcolor="white", darkcolor="#888879")
        style.map("TButton", relief=[("pressed", "sunken")], background=[("active", "#fff9dc")])
        style.configure("TNotebook.Tab", padding=(12, 5))
        style.map("TNotebook.Tab", background=[("selected", "#fffdf4")],
                  foreground=[("selected", "#124e97")])
        style.configure("TEntry", fieldbackground="white")
        style.configure("Section.TLabel", foreground="#114b94", font=("TkDefaultFont", 11, "bold"))

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg="#174da7", padx=18, pady=9)
        header.pack(fill="x")
        badge = tk.Canvas(header, width=38, height=38, bg="#174da7", highlightthickness=0)
        badge.pack(side="left", padx=(0, 12))
        badge.create_rectangle(2, 2, 36, 36, fill="#f4fbff", outline="#84b9ff", width=2)
        badge.create_polygon(16, 8, 23, 8, 23, 15, 30, 15, 30, 22, 23, 22,
                             23, 30, 16, 30, 16, 22, 9, 22, 9, 15, 16, 15, fill="#278448")
        tk.Label(header, text="节点医生", bg="#174da7", fg="white",
                 font=("TkDefaultFont", 20, "bold")).pack(side="left")
        tk.Label(header, text="线路体检控制台", bg="#174da7", fg="#e0eeff").pack(side="right")
        footer = ttk.Frame(self, relief="sunken", padding=(8, 3))
        footer.pack(side="bottom", fill="x")
        self.file_status = ttk.Label(footer)
        self.file_status.pack(side="left")
        self.status = ttk.Label(footer, text="医生未运行")
        self.status.pack(side="right")
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=14, pady=(8, 0))
        ttk.Button(bar, text="打开配置", command=self._choose_config).pack(side="left")
        ttk.Button(bar, text="保存配置", style="Accent.TButton", command=self._save_config).pack(side="left", padx=8)
        ttk.Button(bar, text="启动医生", style="Accent.TButton", command=self._start).pack(side="left", padx=(20, 8))
        ttk.Button(bar, text="停止医生", style="Danger.TButton", command=self._stop).pack(side="left")
        self.path_label = ttk.Label(bar, text=CONFIG.name, style="Muted.TLabel")
        self.path_label.pack(side="right")
        hint = ttk.Label(self, style="Muted.TLabel",
                         text="连续两次联网检查失败才寻找其他线路。网站检查只报告结果。")
        hint.pack(fill="x", padx=24, pady=(4, 8))

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        quick_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        self.rules_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        self.jp_panel = JpPanel(self.tabs, self._raw_config)
        config_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        log_frame = ttk.Frame(self.tabs, style="Card.TFrame")
        self.tabs.add(self.rules_frame, text="体检设置")
        self.tabs.add(quick_frame, text="间隔与监测")
        self.quick_frame = quick_frame
        self.tabs.enable_traversal()
        self.tabs.add(self.jp_panel, text="日服深度体检")
        self.tabs.add(config_frame, text="高级设置 · TOML")
        self.tabs.add(log_frame, text="运行日志")

        self._build_quick(quick_frame)
        self._build_rules()
        self.tabs.bind("<<NotebookTabChanged>>", self._refresh_rules)
        self.tabs.bind("<<NotebookTabChanged>>", self._refresh_jp, add="+")

        self.editor = tk.Text(config_frame, wrap="none", undo=True, bg="#ffffff", fg="#182331",
                              insertbackground="black", selectbackground="#2563eb", relief="flat",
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
                  background="#ece9d8", foreground="#164b8a").grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(content, text="保存后，下次启动医生时使用新设置。",
                  background="#ece9d8", foreground="#515969").grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 12))
        self.quick_vars = {}
        self.quick_baseline = {}
        fields = [("体检间隔（秒）", "check_every", 20), ("全灭重试（秒）", "dead_retry", 60),
                  ("体检超时（秒）", "probe_timeout", 6), ("延迟上限（毫秒）", "delay_limit", 4000)]
        for index, (label, key, default) in enumerate(fields):
            row, col = 2 + index // 2, (index % 2) * 2
            ttk.Label(content, text=label, background="#ece9d8", foreground="#253043").grid(row=row, column=col, sticky="w", pady=7)
            var = tk.StringVar(value=str(default))
            self.quick_vars[key] = var
            ttk.Entry(content, textvariable=var, width=14).grid(row=row, column=col + 1, sticky="w", padx=(12, 32), pady=7)

        ttk.Separator(content).grid(row=5, column=0, columnspan=4, sticky="ew", pady=10)
        self.heartbeat_enabled = tk.BooleanVar()
        ttk.Checkbutton(
            content, text="监测 OpenAI 官方服务状态", variable=self.heartbeat_enabled,
            style="NodeDoctor.TCheckbutton", command=self._set_heartbeat,
        ).grid(row=6, column=0, columnspan=4, sticky="w")
        self.heartbeat_status = ttk.Label(content, text="心跳未运行", background="#ece9d8", foreground="#253043")
        self.heartbeat_status.grid(row=7, column=0, columnspan=4, sticky="w", pady=(4, 16))
        ttk.Button(content, text="应用快速设置", style="Accent.TButton",
                   command=self._apply_quick).grid(row=8, column=0, sticky="w")

    def _build_rules(self) -> None:
        page = self.rules_frame
        page.columnconfigure((0, 1, 2), weight=1, uniform="lists")
        page.rowconfigure(5, weight=1)
        sites_bar = ttk.Frame(page)
        sites_bar.grid(row=0, column=0, columnspan=3, sticky="ew", padx=12, pady=(12, 2))
        ttk.Label(sites_bar, text="1   网站检查", style="Section.TLabel").pack(side="left", padx=(0, 18))
        self.site_vars = {}
        for key, (label, _) in SITE_PRESETS.items():
            var = self.site_vars[key] = tk.BooleanVar()
            ttk.Checkbutton(sites_bar, text=label, variable=var,
                            command=self._change_sites).pack(side="left", padx=(0, 12))
        self.site_button = ttk.Button(sites_bar, text="检查当前出口", command=self._check_sites)
        self.site_button.pack(side="left")
        self.site_result = ttk.Label(page, text="勾选后点「检查当前出口」。网站检查不触发换线。",
                                     style="Muted.TLabel")
        self.site_result.grid(row=1, column=0, columnspan=3, sticky="w", padx=12)
        group_bar = ttk.Frame(page)
        group_bar.grid(row=2, column=0, columnspan=3, sticky="ew", padx=12, pady=10)
        ttk.Label(group_bar, text="2   选择策略组", style="Section.TLabel").pack(side="left")
        self.target_picker = ttk.Combobox(group_bar, state="readonly", width=24)
        self.target_picker.pack(side="left", padx=10)
        self.target_picker.bind("<<ComboboxSelected>>", self._select_target)
        ttk.Button(group_bar, text="更改组名…", command=self._rename_group).pack(side="left")
        ttk.Label(group_bar, text="策略组是客户端里的一组线路。", style="Muted.TLabel").pack(side="left", padx=8)
        node_bar = ttk.Frame(page)
        node_bar.grid(row=3, column=0, columnspan=3, sticky="ew", padx=12)
        ttk.Label(node_bar, text="3   安排线路顺序", style="Section.TLabel").pack(side="left")
        ttk.Button(node_bar, text="读取本组节点", command=self._fetch_nodes).pack(side="left", padx=10)
        self.rules_hint = ttk.Label(node_bar, style="Muted.TLabel")
        self.rules_hint.pack(in_=node_bar, side="left")
        lists = []
        for column, label in enumerate(("可选节点", "优先使用（从上往下试）", "不使用")):
            ttk.Label(page, text=label).grid(row=4, column=column, sticky="w", padx=10, pady=(8, 3))
            frame = ttk.Frame(page)
            frame.grid(row=5, column=column, sticky="nsew", padx=10)
            nodes = tk.Listbox(frame, height=5, width=14, exportselection=False, bg="#ffffff",
                               fg="#182331", selectbackground="#2563eb", font=("Segoe UI", 10))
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
            (("设为优先", lambda: self._edit_list("preference", "add")),
             ("不使用", lambda: self._edit_list("blacklist", "add"))),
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

    def _rename_group(self):
        index = self.target_picker.current()
        if index < 0:
            return
        old = self._raw_config()["targets"][index]["group"]
        name = simpledialog.askstring("更改策略组", "输入客户端里显示的完整策略组名：",
                                      initialvalue=old, parent=self)
        if name and name.strip() != old and name.strip() and self._update_editor({"group": name.strip()}, index):
            self._refresh_rules()

    def _quick_changed(self):
        return any(var.get() != self.quick_baseline.get(key) for key, var in self.quick_vars.items())

    def _can_leave(self):
        edited = self.editor.get("1.0", "end-1c") != self.loaded_text or self._quick_changed()
        if not edited:
            return True
        save = messagebox.askyesnocancel("未保存的设置", "要先保存当前修改吗？", parent=self)
        return save is False or (save is True and self._save_config())

    def _modified(self, _event=None):
        if self.editor.edit_modified():
            self.editor.edit_modified(False)
        text = self.editor.get("1.0", "end-1c")
        dirty = text != self.saved_text or self._quick_changed()
        status = "配置未保存" if dirty else "配置已保存"
        self.file_status.configure(text=f"{status}  │  保存后，下次启动医生时生效")

    def _refresh_rules(self, _event=None) -> None:
        if self.tabs.select() == str(self.quick_frame) and not self._quick_changed():
            self._sync_quick_from_editor()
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
                    nodes.itemconfigure("end", foreground="#9b4600")
                    missing += 1
        hint = "从左栏选节点，再点「设为优先」或「不使用」。"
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
        self._save_config()

    def _check_sites(self) -> None:
        sites = tuple(key for key, var in self.site_vars.items() if var.get())
        if not sites:
            self.site_result.configure(text="请先勾选要检查的网站。")
            return
        try:
            raw = self._raw_config()
            controllers = [Controller(c["api"], c["proxy"]) for c in raw["controllers"]]
            timeout = int(self.quick_vars["probe_timeout"].get())
            if timeout <= 0:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            self.site_result.configure(text="请检查控制口、代理地址和体检超时设置。")
            return
        updates = SimpleQueue()
        self.site_button.configure(state="disabled")
        self.site_result.configure(text="正在检查当前出口…")

        def work():
            try:
                ctl = find_controller(controllers)
                if ctl is None:
                    updates.put("未连接代理客户端，请先打开客户端。")
                    return
                results = check_sites(ctl, sites, timeout)
                updates.put("　".join(f"{name} 入口{'可访问' if ok else '未通过检查'}"
                                     for name, ok in results.items()) + "。仅供参考，不触发换线。")
            except Exception:
                updates.put("网站检查未完成，请检查代理设置。")

        def poll():
            try:
                result = updates.get_nowait()
            except Empty:
                self.after(100, poll)
                return
            self.site_button.configure(state="normal")
            self.site_result.configure(text=result)

        Thread(target=work, daemon=True).start()
        poll()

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
        self.saved_text = None
        if not self.config_path.exists():
            example = ROOT / "config.example.toml"
            if example.exists():
                self.editor.insert("1.0", example.read_text(encoding="utf-8"))
                self._sync_quick_from_editor()
            self.loaded_text = self.editor.get("1.0", "end-1c")
            return
        self.saved_text = self.config_path.read_text(encoding="utf-8")
        self.loaded_text = self.saved_text
        self.editor.insert("1.0", self.saved_text)
        self._sync_quick_from_editor()

    def _sync_quick_from_editor(self) -> None:
        try:
            raw = tomllib.loads(self.editor.get("1.0", "end-1c"))
        except tomllib.TOMLDecodeError:
            return
        for key, var in self.quick_vars.items():
            default = {"check_every": 20, "dead_retry": 60, "probe_timeout": 6, "delay_limit": 4000}[key]
            var.set(str(raw.get(key, default)))
            self.quick_baseline[key] = var.get()
        self.heartbeat_enabled.set(raw.get("openai_heartbeat", False))

    def _choose_config(self) -> None:
        selected = filedialog.askopenfilename(title="选择 TOML 配置", initialdir=ROOT,
                                              filetypes=[("TOML 配置", "*.toml"), ("所有文件", "*.*")])
        if not selected or not self._can_leave():
            return
        self.config_path = Path(selected)
        self.path_label.configure(text=self.config_path.name)
        self.editor.delete("1.0", "end")
        self._load_config()
        self._refresh_rules()
        self._refresh_jp()

    def _save_config(self) -> bool:
        try:
            text = self.editor.get("1.0", "end-1c")
            tomllib.loads(text)
            changed = {key: int(var.get()) for key, var in self.quick_vars.items()
                       if var.get() != self.quick_baseline.get(key)}
            if any(value < 0 for value in changed.values()):
                raise ValueError("间隔和延迟需填写非负整数")
            if changed:
                text = update_toml(text, changed)
            self.config_path.write_text(text, encoding="utf-8")
            if changed:
                self.editor.delete("1.0", "end")
                self.editor.insert("1.0", text)
            self._sync_quick_from_editor()
        except (OSError, ValueError) as exc:
            messagebox.showerror("保存失败", str(exc))
            return False
        self.loaded_text = self.saved_text = text
        self._modified()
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
        if not self._can_leave():
            return
        self._stop()
        self.destroy()


if __name__ == "__main__":
    NodeDoctorGUI().mainloop()
