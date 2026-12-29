"""Headless Edge smoke for the v0.1 strategy-research UI.

Starts the local Bubble HTTP bridge on a throw-away data root, opens the page
in headless Edge through the DevTools protocol, clicks "运行本地历史回测",
and checks that the page shows the result and that the HTML report builder
runs without error.

Run from the project root:
    python scripts/stage5_ui_smoke.py
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5.service import Stage5Service
from bubble.stage5.webapp import start_server

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
CDP_PORT = 9347


class WS:
    def __init__(self, url: str):
        assert url.startswith("ws://")
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=240)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        assert b" 101 " in buf.split(b"\r\n", 1)[0], buf[:200]
        self._buf = buf.split(b"\r\n\r\n", 1)[1]

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, obj: dict) -> None:
        data = json.dumps(obj).encode("utf-8")
        mask = os.urandom(4)
        n = len(data)
        header = bytes([0x81])
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(header + mask + masked)

    def recv(self) -> dict:
        while True:
            b1, b2 = self._read(2)
            opcode = b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            masked = bool(b2 & 0x80)
            mask = self._read(4) if masked else b"\x00" * 4
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._read(n))) if masked else self._read(n)
            if opcode == 0x9:  # ping -> pong
                self.sock.sendall(b"\x8a\x80" + os.urandom(4))
                continue
            if opcode in (0x1, 0x2):
                return json.loads(payload.decode("utf-8"))

    def call(self, ident: int, expression: str, *, await_promise: bool = True) -> dict:
        self.send({"id": ident, "method": "Runtime.evaluate",
                   "params": {"expression": expression, "awaitPromise": await_promise,
                              "returnByValue": True}})
        while True:
            msg = self.recv()
            if msg.get("id") == ident:
                return msg


def main() -> int:
    if not Path(EDGE).exists():
        print("SKIP: Edge not found", EDGE)
        return 2
    root = ROOT / "build" / "ui-smoke-root"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    svc = Stage5Service(root=root)
    # A smaller board keeps the headless click test fast; production defaults
    # to main board, which is covered by the service-level backtest smoke.
    svc.settings["boards"] = ["star"]
    server, url = start_server(svc, ROOT / "bubble" / "stage5" / "ui")
    def _serve() -> None:
        try:
            server.serve_forever()
        except OSError:
            pass
    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    profile = Path(r"C:\Temp\Bubble\ui-smoke-profile")
    profile.mkdir(parents=True, exist_ok=True)
    edge = subprocess.Popen(
        [EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
         "--disable-features=msEdgeFirstRunExperience", f"--remote-debugging-port={CDP_PORT}",
         "--window-size=1500,950", f"--user-data-dir={profile}", url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    ws = None
    try:
        target = None
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json", timeout=2) as r:
                    pages = json.loads(r.read().decode("utf-8"))
                target = next((p for p in pages if p.get("type") == "page" and p.get("url", "").startswith(url)), None)
                if target:
                    break
            except Exception:
                pass
            time.sleep(0.3)
        if not target:
            print("FAIL: Edge CDP page not found")
            return 1
        ws = WS(target["webSocketDebuggerUrl"])
        boot_val = None
        for i in range(60):
            time.sleep(0.5)
            boot = ws.call(100 + i, "JSON.stringify({title:document.title, ready:document.readyState, fn:typeof runLocalBacktest, opts:(document.getElementById('researchStage')?[...document.getElementById('researchStage').options].map(o=>o.value):[])})")
            boot_val = boot.get("result", {}).get("result", {}).get("value")
            if boot_val and '"ready":"complete"' in boot_val and '"fn":"function"' in boot_val and not boot_val.endswith('[]}'):
                break
        print("BOOT", boot_val)
        if not boot_val or '"fn":"function"' not in boot_val:
            return 1
        started = time.time()
        expr = """
        (async()=>{
          const sel=document.getElementById('researchStage');
          if(!sel || !sel.options.length) return {error:'no stage option'};
          sel.value=sel.options[0].value;
          document.getElementById('btStart').value='2024-01-01';
          document.getElementById('btEnd').value='2024-02-29';
          await runLocalBacktest();
          const r=window.LAST_LOCAL_BT;
          return {stage:sel.value, has:!!r, ret:r&&r.total_return, eq:(r&&r.equity_curve||[]).length,
                  trades:(r&&r.trade_records||[]).length, candidates:r&&r.candidates,
                  text:document.getElementById('localBtBox').innerText.slice(0,260)};
        })()
        """
        res = ws.call(2, expr)
        print("BACKTEST_SECONDS", round(time.time() - started, 1))
        val = res.get("result", {}).get("result", {}).get("value")
        print("BACKTEST", json.dumps(val, ensure_ascii=False))
        report = ws.call(3, """
        (()=>{ if(typeof downloadLocalBacktestReport!=='function') return {error:'no report function'};
          let sz=0,dl=''; URL.createObjectURL=(b)=>{window.__sz=b.size; return 'blob:test'};
          HTMLAnchorElement.prototype.click=function(){window.__dl=this.download};
          downloadLocalBacktestReport();
          return {size:window.__sz, download:window.__dl, fn:typeof downloadLocalBacktestReport}; })()
        """)
        print("REPORT", json.dumps(report.get("result", {}).get("result", {}).get("value"), ensure_ascii=False))
        started_multi = time.time()
        multi = ws.call(4, """
        (async()=>{
          const m=document.getElementById('multiStages');
          if(!m || m.options.length<2) return {error:'need 2 stages'};
          [...m.options].slice(0,2).forEach(o=>o.selected=true);
          document.getElementById('multiWeights').value='1,1';
          await runMultiBacktest();
          const r=window.LAST_MULTI_BT;
          return {has:!!r, stages:r&&r.stage_ids, eq:(r&&r.equity_curve||[]).length,
                  trades:(r&&r.trade_records||[]).length, breakdown:(r&&r.stage_breakdown||[]).length,
                  total_return:r&&r.total_return, text:document.getElementById('multiBtBox').innerText.slice(0,260)};
        })()
        """)
        print("MULTI_SECONDS", round(time.time() - started_multi, 1))
        mval = multi.get("result", {}).get("result", {}).get("value")
        print("MULTI", json.dumps(mval, ensure_ascii=False))
        mreport = ws.call(5, """
        (()=>{ if(typeof downloadMultiBacktestJson!=='function') return {error:'no multi report fn'};
          let sz=0,dl=''; URL.createObjectURL=(b)=>{window.__msz=b.size; return 'blob:test'};
          HTMLAnchorElement.prototype.click=function(){window.__mdl=this.download};
          downloadMultiBacktestJson();
          return {size:window.__msz, download:window.__mdl}; })()
        """)
        print("MULTI_REPORT", json.dumps(mreport.get("result", {}).get("result", {}).get("value"), ensure_ascii=False))
        ok = bool(isinstance(val, dict) and val.get("has") and (val.get("eq") or 0) > 1 and report.get("result", {}).get("result", {}).get("value", {}).get("size", 0) > 1000)
        ok = ok and bool(isinstance(mval, dict) and mval.get("has") and mval.get("breakdown") == 2 and (mval.get("eq") or 0) > 1)
        ok = ok and mreport.get("result", {}).get("result", {}).get("value", {}).get("size", 0) > 500
        print("RESULT", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        try:
            if ws:
                ws.sock.close()
        except Exception:
            pass
        subprocess.run(["taskkill", "/PID", str(edge.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            server.shutdown()
            thread.join(timeout=3)
            server.server_close()
        except Exception:
            pass
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
