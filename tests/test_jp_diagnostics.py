import gzip
import http.server
import io
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import node_doctor_jp as jp
from node_doctor import Controller, line_guard


class WasmResponse(io.BytesIO):
    status = 200
    url = jp.WASM_REFERENCE

    def __init__(self, body, length):
        super().__init__(body)
        self.headers = {"Content-Length": str(length)}


class WasmTests(unittest.TestCase):
    def test_rejects_truncated_gzip_even_if_content_length_matches(self):
        complete = gzip.compress(b"\0asm\x01\0\0\0")
        truncated = complete[:-4]
        cases = (
            (complete, len(complete), True),
            (truncated, len(complete), False),
            (truncated, len(truncated), False),
            (b"<html>", 6, False),
        )
        for body, size, valid in cases:
            with self.subTest(size=size, valid=valid), patch.object(jp, "opener") as opener:
                opener.return_value.open.return_value = WasmResponse(body, size)
                result = jp.check_wasm(Controller("", ""), jp.WASM_REFERENCE)
                self.assertEqual(result.startswith("下载完整"), valid, result)


class MockSelector(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        data = {"type": "Selector", "now": self.server.node, "all": ["original", "trial", "manual"]}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.node = json.loads(body)["name"]
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_args):
        pass


@unittest.skipUnless(sys.platform == "win32", "Windows desktop trial")
class TrialTests(unittest.TestCase):
    def test_expiry_early_restore_manual_change_and_closed_window(self):
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockSelector) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            api = f"http://127.0.0.1:{server.server_port}"
            script = Path(jp.__file__).resolve()
            try:
                for action in ("expiry", "restore", "manual", "close"):
                    with self.subTest(action=action):
                        server.node = "original"
                        seconds = 1 if action in ("expiry", "close") else 15
                        arguments = json.dumps([api, api, "group", "trial", seconds])
                        with subprocess.Popen(
                            [sys.executable, str(script), "--trial", arguments],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
                        ) as trial:
                            active = json.loads(trial.stdout.readline())
                            self.assertEqual(active[:3], ["active", "original", "trial"])
                            self.assertEqual(server.node, "trial")
                            with line_guard(Controller(api, api), "group") as available:
                                self.assertFalse(available)
                            if action == "manual":
                                server.node = "manual"
                            if action == "close":
                                trial.stdin.close()
                                trial.stdout.close()
                                trial.wait(timeout=8)
                            else:
                                trial.communicate("restore\n" if action == "restore" else "", timeout=8)
                            self.assertEqual(trial.returncode, 0)
                            self.assertEqual(server.node, "manual" if action == "manual" else "original")
            finally:
                server.shutdown()
                worker.join()
