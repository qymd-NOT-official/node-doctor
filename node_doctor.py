#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""node-doctor · 节点医生——代理出口死了，自动换活节点。

机场节点的死活按小时翻篇，而客户端自带的「自动选择」只看延迟，
不懂「这个节点能不能打开你要上的那个站」。节点医生用**真实目标**
体检：你要哪个站通，就测哪个站；不通就按你的偏好名单换到活的。

它只做两件事：通过 mihomo 兼容控制口（Clash / SakuraCat 及各类
套壳客户端通用）测速、切节点。不碰配置文件，不改系统代理。

零依赖，纯标准库，Python 3.11+。

用法：
    python node_doctor.py              常驻守护（出口死了才出手，平时不打扰）
    python node_doctor.py --once       体检一轮就退出（演示 / 排障用）
    python node_doctor.py -c my.toml   指定配置文件（默认读同目录 config.toml）
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import tomllib
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Controller:
    api: str    # mihomo 兼容控制口
    proxy: str  # 对应的本地代理口


@dataclass
class Target:
    name: str
    group: str           # 控制口里的策略组名
    probe_url: str       # 体检目标：拿得到 expect 状态码才算通
    expect: int
    preference: list[str]
    blacklist: list[str]


@dataclass
class Config:
    check_every: int
    dead_retry: int
    probe_timeout: int
    delay_limit: int
    log_path: Path
    controllers: list[Controller]
    targets: list[Target]


def load_config(path: Path) -> Config:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    log_path = Path(raw.get("log_path", "node_doctor.log"))
    if not log_path.is_absolute():
        log_path = path.parent / log_path
    return Config(
        check_every=int(raw.get("check_every", 20)),
        dead_retry=int(raw.get("dead_retry", 60)),
        probe_timeout=int(raw.get("probe_timeout", 6)),
        delay_limit=int(raw.get("delay_limit", 4000)),
        log_path=log_path,
        controllers=[Controller(api=c["api"], proxy=c["proxy"])
                     for c in raw.get("controllers", [])],
        targets=[Target(
            name=t.get("name", t["group"]),
            group=t["group"],
            probe_url=t["probe_url"],
            expect=int(t.get("expect", 204)),
            preference=list(t.get("preference", [])),
            blacklist=list(t.get("blacklist", [])),
        ) for t in raw.get("targets", [])],
    )


CFG: Config  # main() 里赋值，全局唯一一份


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with CFG.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        if CFG.log_path.stat().st_size > 512 * 1024:  # 半 MB 封顶，砍头留尾
            tail = CFG.log_path.read_text(encoding="utf-8").splitlines(True)[-500:]
            CFG.log_path.write_text("".join(tail), encoding="utf-8")
    except OSError:
        pass


def _open(req: urllib.request.Request, timeout: float = 6):
    return urllib.request.urlopen(req, timeout=timeout)


def find_controller() -> Controller | None:
    """按配置顺序找一个活着的控制口；都没有 = 客户端没开。"""
    for ctl in CFG.controllers:
        try:
            _open(urllib.request.Request(f"{ctl.api}/version"), timeout=3)
            return ctl
        except Exception:
            continue
    return None


def net_ok(ctl: Controller, target: Target) -> bool:
    """真实目标体检：走代理口拿到期望状态码才算通。"""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": ctl.proxy, "https": ctl.proxy}))
    try:
        resp = opener.open(target.probe_url, timeout=CFG.probe_timeout)
        return resp.status == target.expect
    except urllib.error.HTTPError as e:
        return e.code == target.expect  # 有些目标正常回复就是 4xx（如 401/421）
    except Exception:
        return False


def delay(ctl: Controller, target: Target, node: str) -> int:
    """让内核用该节点自己去测体检目标；测不动 = 死。"""
    enc = urllib.parse.quote(node)
    url = (f"{ctl.api}/proxies/{enc}/delay"
           f"?timeout={CFG.delay_limit}&url={urllib.parse.quote(target.probe_url)}")
    try:
        resp = _open(urllib.request.Request(url), timeout=CFG.delay_limit / 1000 + 2)
        return json.loads(resp.read()).get("delay", 99999)
    except Exception:
        return 99999


def pin(ctl: Controller, group: str, node: str) -> None:
    body = json.dumps({"name": node}).encode()
    _open(urllib.request.Request(
        f"{ctl.api}/proxies/{urllib.parse.quote(group)}",
        data=body, method="PUT",
        headers={"Content-Type": "application/json"}), timeout=5)


def current(ctl: Controller, group: str) -> str:
    try:
        resp = _open(urllib.request.Request(
            f"{ctl.api}/proxies/{urllib.parse.quote(group)}"), timeout=3)
        return json.loads(resp.read()).get("now", "?")
    except Exception:
        return "?"


def fix(ctl: Controller, target: Target) -> bool:
    log(f"「{target.name}」出口不通，当前节点「{current(ctl, target.group)}」，开始扫活口…")
    banned = set(target.blacklist)
    for node in target.preference:
        if node in banned:
            continue
        ms = delay(ctl, target, node)
        if ms >= CFG.delay_limit:
            continue
        try:
            pin(ctl, target.group, node)
        except Exception:
            continue
        if net_ok(ctl, target):
            log(f"✓ 「{target.name}」换到「{node}」（{ms}ms），网活了")
            return True
    log(f"「{target.name}」偏好名单全灭，躺平 {CFG.dead_retry} 秒等回潮…")
    time.sleep(CFG.dead_retry)
    return net_ok(ctl, target)


def ward_round(ctl: Controller) -> None:
    for target in CFG.targets:
        if not net_ok(ctl, target):
            fix(ctl, target)


def main() -> None:
    global CFG
    # 节点名可能带 emoji，Windows 老控制台是 GBK：统一切 utf-8，
    # 实在编不了的字符降级替换，绝不因为打印崩掉正事。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="节点医生：代理出口死了自动换活节点")
    ap.add_argument("-c", "--config", default=str(Path(__file__).with_name("config.toml")))
    ap.add_argument("--once", action="store_true", help="体检一轮就退出")
    ap.add_argument("--report-status", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    cfg_path = Path(args.config)
    if not cfg_path.exists():
        sys.exit(f"找不到配置文件 {cfg_path}——把 config.example.toml 复制一份改成你的。")
    CFG = load_config(cfg_path)
    if not CFG.controllers or not CFG.targets:
        sys.exit("配置文件里 controllers 和 targets 都不能为空。")

    if args.once:
        ctl = find_controller()
        if ctl is None:
            sys.exit("控制口都没活着：代理客户端没开？")
        log(f"控制口 {ctl.api}，开始一轮体检…")
        ward_round(ctl)
        for target in CFG.targets:
            state = "通" if net_ok(ctl, target) else "不通"
            log(f"「{target.name}」：{state}（当前节点「{current(ctl, target.group)}」）")
        return

    log("节点医生上岗（出口死了才出手，平时不打扰）")
    attached = ""
    while True:
        ctl = find_controller()
        if ctl is None:
            if attached is not None:
                if args.report_status:
                    print("STATUS waiting", flush=True)
                log("等待代理客户端连接，连上后自动开始体检…")
                attached = None
            time.sleep(CFG.check_every)
            continue
        if attached != ctl.api:
            if args.report_status:
                print("STATUS connected", flush=True)
            groups = "、".join(f"「{t.name}」钉「{current(ctl, t.group)}」" for t in CFG.targets)
            log(f"已连接控制口 {ctl.api}，{groups}")
            attached = ctl.api
        ward_round(ctl)
        time.sleep(CFG.check_every)


if __name__ == "__main__":
    main()
