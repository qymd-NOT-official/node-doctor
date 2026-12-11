"""On-demand Japanese game diagnostics and timed proxy trials."""

from __future__ import annotations

import gzip
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from contextlib import suppress
from http.client import HTTPException
from pathlib import Path
from threading import Event, Thread

from node_doctor import Controller, current, line_guard, pin


DMM_ENTRY = "https://pc-play.games.dmm.com/play/tohken/"
DMM_HOSTS = {"pc-play.games.dmm.com", "play.games.dmm.com", "accounts.dmm.com"}
WASM_HOST = "static.touken-ranbu.jp"
WASM_REFERENCE = f"https://{WASM_HOST}/webgl/ja/354/game/touken.wasm.gz?ver=354"
TRIAL_SECONDS = 300
NETWORK_ERRORS = (OSError, ValueError, HTTPException)


def is_wasm_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return bool(parsed.scheme == "https" and parsed.netloc == WASM_HOST
                and re.fullmatch(r"/webgl/ja/\d+/game/touken\.wasm(?:\.gz)?", parsed.path))


class OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: set[str]):
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != "https" or parsed.netloc not in self.allowed_hosts:
            raise ValueError("跳转到非预期网址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener(ctl: Controller, allowed_hosts: set[str]) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"https": ctl.proxy}), OfficialRedirect(allowed_hosts),
    )


def check_entry(ctl: Controller) -> str:
    try:
        with opener(ctl, DMM_HOSTS).open(DMM_ENTRY, timeout=8) as response:
            if response.status == 200:
                destination = urllib.parse.urlsplit(response.url)
                if destination.hostname == "accounts.dmm.com":
                    return "能打开，已到 DMM 登录页"
                if destination.path.rstrip("/") in ("/play/tohken", "/game/tohken"):
                    return "能打开刀剑乱舞日服入口"
    except urllib.error.HTTPError as error:
        return f"入口未通过（HTTP {error.code}）"
    except NETWORK_ERRORS:
        return "入口未通过（连接超时、中断或异常跳转）"
    return "入口未通过（响应异常）"


def check_wasm(ctl: Controller, url: str) -> str:
    started = time.monotonic()
    limit = 64 * 1024 * 1024
    try:
        if not is_wasm_url(url):
            raise ValueError("启动文件地址不是官方 WASM 地址")
        with opener(ctl, {WASM_HOST}).open(url, timeout=12) as response:
            if response.status != 200 or not is_wasm_url(response.url):
                raise ValueError("启动文件响应异常")
            length = response.headers.get("Content-Length")
            expected = int(length) if length is not None else None
            if expected is not None and not 0 < expected <= limit:
                raise ValueError("启动文件大小异常")
            body = io.BytesIO()
            while chunk := response.read1(256 * 1024):
                if body.tell() + len(chunk) > limit or time.monotonic() - started > 75:
                    raise ValueError("下载超出大小或时间限制")
                body.write(chunk)
            size = body.tell()
        if expected is not None and size != expected:
            raise ValueError(f"文件只收到 {size:,} / {expected:,} 字节")
        body.seek(0)
        compressed = body.read(2) == b"\x1f\x8b"
        body.seek(0)
        if compressed:
            with gzip.GzipFile(fileobj=body) as payload:
                if payload.read(8) != b"\0asm\x01\0\0\0":
                    raise ValueError("下载内容不是有效 WASM")
                remaining = 256 * 1024 * 1024
                while chunk := payload.read(1024 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("解压后的文件大小异常")
        elif body.read(8) != b"\0asm\x01\0\0\0" or expected is None or url.split("?")[0].endswith(".gz"):
            raise ValueError("启动文件格式异常或无法确认完整性")
        return f"下载完整 · {size / 1_000_000:.1f} MB · {time.monotonic() - started:.1f} 秒"
    except urllib.error.HTTPError as error:
        return f"下载失败（HTTP {error.code}）"
    except (EOFError, HTTPException, OSError, zlib.error):
        return "下载中断或压缩校验失败"
    except ValueError as error:
        return str(error)


def _inspect_browser() -> dict[str, str]:
    from touken import jp_browser_probe, jp_listener
    from touken.jp_browser import JpBrowser
    from touken.jp_sally import JpNavigator

    result = {"home": "未找到日服游戏页，请先从まあ丸打开日服"}
    rows = jp_listener._http_json("/json/list") or []
    pages = [row for row in rows if jp_browser_probe.is_game_page(row)]
    if len(pages) != 1:
        if pages:
            result["home"] = "打开了多个日服页面，无法确认是哪一个"
        return result
    frames = [row for row in rows
              if row.get("type") == "iframe"
              and str(row.get("url", "")).split("?")[0] == "https://www.touken-ranbu.jp/webgl/iframe"]
    if len(frames) == 1:
        socket = None
        try:
            socket = jp_listener._CdpSocket(frames[0]["webSocketDebuggerUrl"])
            resources = socket.call("Runtime.evaluate", {
                "expression": "performance.getEntriesByType('resource').map(entry => entry.name)",
                "returnByValue": True,
            }, timeout=3)["result"]["value"]
            result["wasm"] = next((url for url in reversed(resources) if is_wasm_url(url)), "")
        except Exception:
            pass
        finally:
            if socket:
                socket.close()
    try:
        with JpBrowser() as browser:
            scene = JpNavigator(None).classify(browser.screenshot())
        result["home"] = {
            "home": "当前画面已识别为本丸",
            "loading": "当前仍在加载，尚未识别到本丸",
        }.get(scene, "当前画面尚未识别到本丸")
    except Exception:
        result["home"] = "找到了日服页面，暂时无法验证游戏画面"
    return result


def browser_observation() -> dict[str, str]:
    default_root = Path(__file__).resolve().parent.parent
    root = Path(os.environ.get("MAAMARU_ROOT", default_root)).resolve()
    if not (root / "touken" / "jp_sally.py").is_file():
        return {"home": "未找到まあ丸开发版，无法自动确认本丸"}
    python = root / ".venv" / "Scripts" / "python.exe"
    try:
        result = subprocess.run(
            [str(python if python.is_file() else sys.executable), "-X", "utf8",
             str(Path(__file__).resolve()), "--browser", str(root.resolve())],
            cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
            timeout=22, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True,
        )
        return json.loads(result.stdout.splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {"home": "まあ丸画面检查不可用或超时"}


def selector(ctl: Controller, group: str) -> tuple[str, list[str]]:
    endpoint = f"{ctl.api.rstrip('/')}/proxies/{urllib.parse.quote(group, safe='')}"
    with urllib.request.urlopen(endpoint, timeout=4) as response:
        data = json.load(response)
    if data.get("type", "").lower() != "selector" or not isinstance(data.get("all"), list):
        raise ValueError("请选择可手动切换的策略组")
    selected = data.get("now")
    if not selected or selected not in data["all"]:
        raise ValueError("无法确认原线路，暂不能试用")
    return selected, data["all"]


def _emit(*values) -> None:
    try:
        print(json.dumps(values, ensure_ascii=True), flush=True)
    except (OSError, ValueError):
        # Closing the GUI must not interrupt rollback or leave a failing final flush.
        with suppress(OSError, ValueError):
            sys.stdout.close()


def run_trial(ctl: Controller, group: str, node: str, seconds: int, early: Event) -> None:
    with line_guard(ctl, group) as available:
        if not available:
            _emit("message", "该策略组正在体检或试用，请稍后再试")
            return
        original = None
        try:
            original, nodes = selector(ctl, group)
            if node not in nodes or node == original:
                _emit("message", "请选择当前线路以外的可用节点")
                return
            if current(ctl, group) != original:
                _emit("message", "当前线路已变化，请重新读取再试用")
                return
            pin(ctl, group, node)
        except (OSError, ValueError):
            _emit("message", "无法确认试用线路，正在核对是否需要切回")
            if original is None:
                return
            seconds = 0
        deadline = time.monotonic() + seconds
        _emit("active", original, node, seconds)
        while not early.wait(min(2, max(0, deadline - time.monotonic()))) and time.monotonic() < deadline:
            if current(ctl, group) not in (node, "?"):
                _emit("message", "已检测到手动换线，保留你新选的线路")
                return
        retry_at = time.monotonic() + 60
        while True:
            selected = current(ctl, group)
            if selected == original:
                _emit("message", f"原线路已恢复 · {original}")
                return
            if selected not in (node, "?"):
                _emit("message", "已检测到其他线路，保留当前选择")
                return
            if selected == node:
                try:
                    pin(ctl, group, original)
                except OSError:
                    pass
                else:
                    if current(ctl, group) == original:
                        _emit("message", f"已切回原线路 · {original}")
                        return
            if time.monotonic() >= retry_at:
                _emit("message", f"无法自动切回，请在樱花猫手动选择 · {original}")
                return
            _emit("retry", f"正在重试切回 · {original}")
            time.sleep(3)


if __name__ == "__main__":
    mode, argument = sys.argv[1:]
    if mode == "--browser":
        sys.path.insert(0, argument)
        print(json.dumps(_inspect_browser(), ensure_ascii=True))
    elif mode == "--trial":
        api, proxy, group, node, seconds = json.loads(argument)
        early = Event()

        def listen():
            if sys.stdin.readline().strip() == "restore":
                early.set()

        Thread(target=listen, daemon=True).start()
        run_trial(Controller(api, proxy), group, node, seconds, early)
