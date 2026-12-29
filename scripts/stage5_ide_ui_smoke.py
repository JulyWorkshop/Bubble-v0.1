"""Headless Edge smoke for the Spyder-style research IDE page."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5.service import Stage5Service
from bubble.stage5.webapp import start_server
from stage5_ui_smoke import EDGE, WS

CDP = 9349


def main() -> int:
    root = ROOT / "build" / "ide-ui-smoke-root"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    svc = Stage5Service(root=root)
    st = svc.research_ide_state()
    project = Path(st["project"])
    script = project / "_bubble_ide_ui_smoke.py"
    script.write_text("import pandas as pd\nprint('IDE UI run ok', pd.__version__)\n", encoding="utf-8")
    server, url = start_server(svc, ROOT / "bubble" / "stage5" / "ui")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    profile = Path(r"C:\Temp\Bubble\ide-ui-smoke-profile")
    profile.mkdir(parents=True, exist_ok=True)
    edge = subprocess.Popen(
        [EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
         "--disable-features=msEdgeFirstRunExperience", f"--remote-debugging-port={CDP}",
         "--window-size=1500,950", f"--user-data-dir={profile}", url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    ws = None
    ok = False
    try:
        target = None
        for _ in range(60):
            try:
                pages = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{CDP}/json", timeout=2).read())
                target = next((p for p in pages if p.get("type") == "page" and p.get("url", "").startswith(url)), None)
                if target:
                    break
            except Exception:
                pass
            time.sleep(0.3)
        if not target:
            print("FAIL: no CDP target")
            return 1
        ws = WS(target["webSocketDebuggerUrl"])
        for i in range(80):
            time.sleep(0.5)
            b = ws.call(100 + i, "JSON.stringify({fn:typeof ideLoad, ready:document.readyState})")
            v = b.get("result", {}).get("result", {}).get("value", "")
            if '"fn":"function"' in v and '"ready":"complete"' in v:
                break
        prep = ws.call(1, "(async()=>{go('ide'); await new Promise(r=>setTimeout(r,1200)); await ideOpen('_bubble_ide_ui_smoke.py'); return JSON.stringify({page:page, project:IDE.project, rel:IDE.rel, len:document.getElementById('ideEditor').value.length, files:document.getElementById('ideFiles').innerText.slice(0,160)});})()")
        print("PREP", prep.get("result", {}).get("result", {}).get("value"))
        run = ws.call(2, "(async()=>{await ideRun(); return JSON.stringify({console:document.getElementById('ideConsole').innerText.slice(0,300), vars:document.getElementById('ideVars').innerText.slice(0,200)});})()")
        val = run.get("result", {}).get("result", {}).get("value", "")
        print("RUN", val)
        ok = "IDE UI run ok" in val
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
        try:
            script.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
