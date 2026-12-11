"""Japanese server checks in the Node Doctor desktop window."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from tkinter import StringVar, ttk

import node_doctor_jp as jp
from node_doctor import Controller, current, find_controller


class JpPanel(ttk.Frame):
    def __init__(self, parent, read_config):
        super().__init__(parent, style="Card.TFrame", padding=(14, 8))
        self.read_config = read_config
        self.events = SimpleQueue()
        self.started = False
        self.busy = False
        self.trial: subprocess.Popen[str] | None = None
        self.deadline = None
        self.connected = None
        self.columnconfigure(1, weight=1)

        ttk.Label(self, text="策略组").grid(row=0, column=0, sticky="w")
        self.group = ttk.Combobox(self, state="readonly")
        self.group.grid(row=0, column=1, sticky="ew", padx=8)
        self.group.bind("<<ComboboxSelected>>", lambda _event: self._forget_nodes())
        self.reload_button = ttk.Button(self, text="读取线路", command=self._read_nodes)
        self.reload_button.grid(row=0, column=2, sticky="ew")

        ttk.Label(self, text="试用节点").grid(row=1, column=0, sticky="w", pady=2)
        self.node = ttk.Combobox(self, state="readonly")
        self.node.grid(row=1, column=1, sticky="ew", padx=8)
        self.node.bind("<<ComboboxSelected>>", lambda _event: self._buttons())
        trial_actions = ttk.Frame(self)
        trial_actions.grid(row=1, column=2, sticky="e")
        self.minutes = ttk.Combobox(trial_actions, values=("1", "3", "5", "10"), state="readonly", width=3)
        self.minutes.set(str(jp.TRIAL_SECONDS // 60))
        self.minutes.pack(side="left")
        ttk.Label(trial_actions, text="分钟").pack(side="left", padx=(2, 5))
        self.try_button = ttk.Button(trial_actions, text="临时试用", command=self._start_trial)
        self.try_button.pack(side="left")
        self.restore_button = ttk.Button(trial_actions, text="立即切回", command=self._restore)
        self.restore_button.pack(side="left", padx=(6, 0))

        self.route = StringVar(value="先读取樱花猫线路，可试用所选节点，也可直接体检当前线路。")
        self.remaining = StringVar()
        ttk.Label(self, textvariable=self.route, wraplength=625).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(4, 0),
        )
        ttk.Label(self, textvariable=self.remaining, style="Muted.TLabel").grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(0, 3),
        )
        ttk.Separator(self).grid(row=4, column=0, columnspan=3, sticky="ew", pady=3)

        self.results = {name: StringVar(value="待检查") for name in ("route", "entry", "wasm", "home")}
        for row, (name, label) in enumerate((
            ("route", "体检线路"), ("entry", "DMM 入口"), ("wasm", "启动文件"), ("home", "游戏画面"),
        ), start=5):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="nw", pady=1)
            ttk.Label(self, textvariable=self.results[name], wraplength=595).grid(
                row=row, column=1, columnspan=2, sticky="w", padx=8, pady=1,
            )
        actions = ttk.Frame(self)
        actions.grid(row=9, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.deep_button = ttk.Button(actions, text="深度体检当前线路", command=self._deep_check)
        self.deep_button.pack(side="left")
        self.home_button = ttk.Button(actions, text="重查游戏画面", command=self._check_home)
        self.home_button.pack(side="left", padx=8)
        self._buttons()
        self.after(250, self._poll)

    def refresh_groups(self):
        selected = self.group.get()
        try:
            groups = list(dict.fromkeys(item["group"] for item in self.read_config().get("targets", [])))
        except (ValueError, KeyError, TypeError):
            groups = []
        self.group.configure(values=groups)
        self.group.set(selected if selected in groups else next(iter(groups), ""))
        if self.group.get() != selected:
            self._forget_nodes()

    def _forget_nodes(self):
        self.connected = None
        self.node.set("")
        self.node.configure(values=())
        if self.trial is None:
            self.route.set("策略组已变更，请读取线路。")
        self._buttons()

    def _buttons(self):
        for button in (self.deep_button, self.home_button):
            button.state(["disabled" if self.busy else "!disabled"])
        self.reload_button.state(["disabled" if self.busy or self.trial else "!disabled"])
        self.group.state(["disabled" if self.busy or self.trial else "!disabled"])
        available = self.connected and self.node.get() and not self.trial and not self.busy
        self.try_button.state(["!disabled" if available else "disabled"])
        self.restore_button.state(["!disabled" if self.trial and self.started else "disabled"])

    def _controller_settings(self):
        return [Controller(entry["api"], entry["proxy"]) for entry in self.read_config().get("controllers", [])]

    def _task(self, work, error_output="message"):
        self.busy = True
        self._buttons()

        def run():
            try:
                work()
            except (OSError, ValueError, TypeError, KeyError):
                self.events.put((error_output, "检查失败，请确认代理客户端和配置"))
            finally:
                self.events.put(("done",))

        Thread(target=run, daemon=True).start()

    def _read_nodes(self):
        try:
            controllers = self._controller_settings()
        except (ValueError, KeyError, TypeError):
            self.route.set("请先修正高级设置中的控制口配置。")
            return
        group = self.group.get()
        if not group:
            self.route.set("请先在高级设置中配置体检目标。")
            return

        def work():
            ctl = find_controller(controllers)
            if not ctl:
                self.events.put(("message", "等待樱花猫或已配置的代理客户端连接"))
                return
            try:
                original, nodes = jp.selector(ctl, group)
            except ValueError as error:
                self.events.put(("message", str(error)))
                return
            self.events.put(("nodes", ctl, original, nodes))

        self._forget_nodes()
        self.route.set("正在读取线路…")
        self._task(work)

    def _deep_check(self):
        try:
            controllers = self._controller_settings()
        except (ValueError, KeyError, TypeError):
            self.results["route"].set("请先修正高级设置中的控制口配置")
            return
        group = self.group.get()

        def work():
            ctl = find_controller(controllers)
            if not ctl or not group:
                self.events.put(("route", "暂不可测，请确认客户端与策略组"))
                for key in ("entry", "wasm"):
                    self.events.put((key, "未执行"))
                self.events.put(("home", jp.browser_observation()["home"]))
                return
            name = current(ctl, group)
            if name == "?":
                self.events.put(("route", "无法确认开始体检时的线路"))
            else:
                self.events.put(("route", name))
            self.events.put(("entry", jp.check_entry(ctl)))
            browser = jp.browser_observation()
            self.events.put(("home", browser["home"]))
            url = browser.get("wasm") or jp.WASM_REFERENCE
            source = "" if browser.get("wasm") else " · 参考版本 354"
            self.events.put(("wasm", "正在下载并校验 WASM…" + source))
            self.events.put(("wasm", jp.check_wasm(ctl, url) + source))
            if current(ctl, group) != name:
                self.events.put(("route", f"开始时为 {name}，结束时线路已变，请重新体检"))

        for name in self.results:
            self.results[name].set("等待检查…")
        self._task(work, "route")

    def _check_home(self):
        self.results["home"].set("正在读取当前游戏画面…")
        self._task(lambda: self.events.put(("home", jp.browser_observation()["home"])), "home")

    def _start_trial(self):
        if not self.connected or not self.node.get() or self.trial:
            return
        script = Path(jp.__file__).resolve()
        args = (self.connected.api, self.connected.proxy, self.group.get(), self.node.get(), int(self.minutes.get()) * 60)
        try:
            self.trial = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(script), "--trial", json.dumps(args)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self.route.set("无法启动试用")
            return
        self.started = False
        self.route.set("正在切换试用线路…")
        self._buttons()

        def read(process):
            with process.stdout as stream:
                for line in stream:
                    self.events.put(json.loads(line))
            process.wait()
            self.events.put(("trial_done", process.returncode))

        Thread(target=read, args=(self.trial,), daemon=True).start()

    def _restore(self):
        if self.trial and self.trial.stdin:
            try:
                self.trial.stdin.write("restore\n")
                self.trial.stdin.flush()
                self.remaining.set("正在切回…")
                self.deadline = None
            except OSError:
                pass

    def _poll(self):
        try:
            while True:
                action, *values = self.events.get_nowait()
                if action in self.results:
                    self.results[action].set(values[0])
                elif action == "done":
                    self.busy = False
                elif action == "message":
                    self.route.set(values[0])
                elif action == "nodes":
                    self.connected, original, nodes = values
                    self.node.configure(values=tuple(node for node in nodes if node != original))
                    if not self.trial:
                        self.route.set(f"当前线路 · {original}")
                elif action == "active":
                    original, node, seconds = values
                    self.started = True
                    self.deadline = time.monotonic() + seconds
                    self.route.set(f"原线路 · {original}\n试用线路 · {node}")
                elif action == "retry":
                    self.deadline = None
                    self.remaining.set(values[0])
                elif action == "trial_done":
                    if self.trial and self.trial.stdin:
                        self.trial.stdin.close()
                    self.trial = self.deadline = None
                    self.started = False
                    self.remaining.set("")
                    if values[0]:
                        self.route.set("试用程序意外退出，请检查樱花猫当前线路")
                self._buttons()
        except Empty:
            pass
        if self.deadline is not None:
            seconds = max(0, math.ceil(self.deadline - time.monotonic()))
            self.remaining.set(f"剩余 {seconds // 60:02d}:{seconds % 60:02d}" if seconds else "正在切回…")
        self.after(250, self._poll)
