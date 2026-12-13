#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""node-doctor · 节点医生——代理出口死了，自动换活节点。

自动换线只看配置的连通性探测。网站检查单独运行，只报告结果。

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
import hashlib
import json
import sys
import time
import tomllib
import urllib.parse
import urllib.request
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path
from threading import Lock, Thread


SITE_PRESETS = {
    "chatgpt": ("ChatGPT", "https://chatgpt.com/"),
    "dmm": ("DMM GAMES", "https://games.dmm.com/"),
}
OPENAI_STATUS_URL = "https://status.openai.com/api/v2/status.json"
LOG_LOCK = Lock()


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
    sites: tuple[str, ...] = ()


@dataclass
class Config:
    check_every: int
    dead_retry: int
    probe_timeout: int
    delay_limit: int
    log_path: Path
    controllers: list[Controller]
    targets: list[Target]
    openai_heartbeat: bool = False


def load_config(path: Path) -> Config:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    for target in raw.get("targets", []):
        sites = target.get("sites", [])
        if not isinstance(sites, list) or any(not isinstance(site, str) or site not in SITE_PRESETS for site in sites):
            raise ValueError("sites 只支持 chatgpt 和 dmm")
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
            sites=tuple(dict.fromkeys(t.get("sites", []))),
        ) for t in raw.get("targets", [])],
        openai_heartbeat=raw.get("openai_heartbeat", False),
    )


CFG: Config  # main() 里赋值，全局唯一一份


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    with LOG_LOCK:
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


def find_controller(controllers: list[Controller]) -> Controller | None:
    """按配置顺序找一个活着的控制口；都没有 = 客户端没开。"""
    for ctl in controllers:
        try:
            with _open(urllib.request.Request(f"{ctl.api}/version"), timeout=3):
                pass
            return ctl
        except Exception:
            continue
    return None


def proxy_opener(ctl: Controller) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": ctl.proxy, "https": ctl.proxy}))


def net_ok(ctl: Controller, target: Target) -> bool:
    return probe_ok(proxy_opener(ctl), target.probe_url, target.expect, CFG.probe_timeout)


def check_sites(ctl: Controller, sites: tuple[str, ...], timeout: int) -> dict[str, bool]:
    """只检查当前出口上的网站，逐项报告。"""
    opener = proxy_opener(ctl)
    return {SITE_PRESETS[key][0]: probe_ok(opener, SITE_PRESETS[key][1], 200, timeout)
            for key in dict.fromkeys(sites)}


def probe_ok(opener: urllib.request.OpenerDirector, url: str, expected: int, timeout: int) -> bool:
    try:
        with opener.open(url, timeout=timeout) as resp:
            return resp.status == expected
    except urllib.error.HTTPError as e:
        e.close()
        return e.code == expected  # 有些目标正常回复就是 4xx（如 401/421）
    except Exception:
        return False


def delay(ctl: Controller, node: str, probe_url: str) -> int:
    """让内核用该节点自己去测体检目标；测不动 = 死。"""
    enc = urllib.parse.quote(node, safe="")
    query = urllib.parse.urlencode({"timeout": CFG.delay_limit, "url": probe_url})
    url = f"{ctl.api}/proxies/{enc}/delay?{query}"
    try:
        resp = _open(urllib.request.Request(url), timeout=CFG.delay_limit / 1000 + 2)
        return json.loads(resp.read()).get("delay", 99999)
    except Exception:
        return 99999


def pin(ctl: Controller, group: str, node: str) -> None:
    body = json.dumps({"name": node}).encode()
    _open(urllib.request.Request(
        f"{ctl.api}/proxies/{urllib.parse.quote(group, safe='')}",
        data=body, method="PUT",
        headers={"Content-Type": "application/json"}), timeout=5)


def current(ctl: Controller, group: str) -> str:
    try:
        resp = _open(urllib.request.Request(
            f"{ctl.api}/proxies/{urllib.parse.quote(group, safe='')}"), timeout=3)
        return json.loads(resp.read()).get("now", "?")
    except Exception:
        return "?"


@contextmanager
def line_guard(ctl: Controller, group: str):
    """Keep a timed trial and routine repair from writing the same selector."""
    if sys.platform != "win32":
        yield True
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    name = hashlib.sha256(f"{ctl.api.rstrip('/')}\n{group}".encode()).hexdigest()
    mutex = kernel.CreateMutexW(None, False, f"Local\\NodeDoctor-{name}")
    if not mutex:
        yield False
        return
    acquired = kernel.WaitForSingleObject(mutex, 0) in (0, 0x80)
    try:
        yield acquired
    finally:
        if acquired:
            kernel.ReleaseMutex(mutex)
        kernel.CloseHandle(mutex)


def fix(ctl: Controller, target: Target, group_targets: list[Target], original: str) -> bool:
    if original == "?":
        log(f"「{target.group}」暂时无法确认当前线路，等下轮再试")
        return False
    if net_ok(ctl, target) or current(ctl, target.group) != original:
        log(f"「{target.name}」复查已恢复或线路已变更，保留当前线路")
        return False
    selected = original
    log(f"「{target.name}」出口不通，当前节点「{original}」，开始扫活口…")
    banned = {node for item in group_targets for node in item.blacklist}
    candidates = dict.fromkeys(node for item in group_targets for node in item.preference)
    urls = dict.fromkeys(item.probe_url for item in group_targets)
    for node in candidates:
        if node == original or node in banned:
            continue
        delays = []
        for url in urls:
            ms = delay(ctl, node, url)
            if ms >= CFG.delay_limit:
                break
            delays.append(ms)
        if len(delays) != len(urls):
            continue
        if selected == original and net_ok(ctl, target):
            log(f"「{target.name}」测速期间已恢复，保留当前线路")
            return False
        if current(ctl, target.group) != selected:
            log(f"「{target.group}」线路已变更，等下轮按新线路体检")
            return False
        try:
            pin(ctl, target.group, node)
        except Exception:
            continue
        selected = node
        log(f"「{target.group}」已试切到「{node}」，复查连通性")
        if all(net_ok(ctl, item) for item in group_targets) and current(ctl, target.group) == selected:
            log(f"✓ 「{target.group}」换到「{node}」（最长 {max(delays)}ms），体检通过")
            return False
    if selected != original and current(ctl, target.group) == selected:
        try:
            pin(ctl, target.group, original)
            log(f"「{target.group}」已恢复原线路「{original}」")
        except Exception:
            log(f"「{target.group}」恢复原线路失败")
    log(f"「{target.group}」没有通过全部体检的候选线路，{CFG.dead_retry} 秒后再试")
    return True


def ward_round(ctl: Controller) -> None:
    groups: dict[str, list[Target]] = {}
    for target in CFG.targets:
        groups.setdefault(target.group, []).append(target)
    for targets in groups.values():
        backoff = False
        with line_guard(ctl, targets[0].group) as available:
            if available:
                original = current(ctl, targets[0].group)
                failed = next((target for target in targets if not net_ok(ctl, target)), None)
                if failed:
                    backoff = fix(ctl, failed, targets, original)
        if backoff:
            time.sleep(CFG.dead_retry)


def openai_heartbeat() -> str:
    try:
        # 公共服务状态独立查询，不经当前待体检的线路。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(OPENAI_STATUS_URL, timeout=CFG.probe_timeout) as response:
            status = json.load(response)["status"]["indicator"]
        if status == "none":
            return "官方状态正常"
        if status in ("minor", "major", "critical", "maintenance"):
            return "官方报告服务异常或维护"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "暂时无法获取官方状态"


def monitor_openai(report_status: bool) -> None:
    previous = None
    while True:
        status = openai_heartbeat()
        if status != previous:
            if report_status:
                report(f"HEARTBEAT {status}")
            log(f"OpenAI 心跳：{status}")
            previous = status
        time.sleep(60)


def report(message: str) -> None:
    with LOG_LOCK:
        print(message, flush=True)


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
    ap.add_argument("--sites-only", action="store_true", help="只检查勾选的网站，不换线")
    ap.add_argument("--once", action="store_true", help="体检一轮就退出")
    ap.add_argument("--report-status", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    cfg_path = Path(args.config)
    if not cfg_path.exists():
        sys.exit(f"找不到配置文件 {cfg_path}——把 config.example.toml 复制一份改成你的。")
    try:
        CFG = load_config(cfg_path)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"配置读取失败：{error}")
    if not CFG.controllers or not CFG.targets:
        sys.exit("配置文件里 controllers 和 targets 都不能为空。")

    if args.sites_only:
        sites = tuple(site for t in CFG.targets for site in t.sites)
        if not sites:
            sys.exit("请先选择要检查的网站")
        ctl = find_controller(CFG.controllers)
        if ctl is None:
            sys.exit("未连接代理客户端")
        for name, ok in check_sites(ctl, sites, CFG.probe_timeout).items():
            log(f"{name} 入口{'可访问' if ok else '未通过检查'}")
        return

    if args.once:
        if CFG.openai_heartbeat:
            log(f"OpenAI 心跳：{openai_heartbeat()}")
        ctl = find_controller(CFG.controllers)
        if ctl is None:
            sys.exit("控制口都没活着：代理客户端没开？")
        log(f"控制口 {ctl.api}，开始一轮体检…")
        ward_round(ctl)
        for target in CFG.targets:
            state = "通" if net_ok(ctl, target) else "不通"
            log(f"「{target.name}」：{state}（当前节点「{current(ctl, target.group)}」）")
        return

    log("节点医生上岗（出口死了才出手，平时不打扰）")
    if CFG.openai_heartbeat:
        Thread(target=monitor_openai, args=(args.report_status,), daemon=True).start()
    attached = ""
    while True:
        ctl = find_controller(CFG.controllers)
        if ctl is None:
            if attached is not None:
                if args.report_status:
                    report("STATUS waiting")
                log("等待代理客户端连接，连上后自动开始体检…")
                attached = None
            time.sleep(CFG.check_every)
            continue
        if attached != ctl.api:
            if args.report_status:
                report("STATUS connected")
            groups = "、".join(f"「{t.name}」钉「{current(ctl, t.group)}」" for t in CFG.targets)
            log(f"已连接控制口 {ctl.api}，{groups}")
            attached = ctl.api
        ward_round(ctl)
        time.sleep(CFG.check_every)


if __name__ == "__main__":
    main()
