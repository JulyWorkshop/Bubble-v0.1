"""Desktop entrypoint for Bubble v0.1 (simulation-only test build)."""

from __future__ import annotations

import threading
import time
import os
import subprocess
import sys
import ctypes
import hashlib
from pathlib import Path
from typing import Any

from bubble.stage5.service import Stage5Service, auto_run_if_due


def _bubble_window_titles() -> list[str]:
    """Return titles of visible top-level windows that look like our app."""
    titles: list[str] = []
    try:
        user32 = ctypes.windll.user32
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lparam):
            try:
                if user32.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(512)
                    user32.GetWindowTextW(hwnd, buf, 512)
                    if "Bubble v0.1" in buf.value:
                        titles.append(buf.value)
            except Exception:
                pass
            return True
        user32.EnumWindows(EnumProc(_cb), 0)
    except Exception:
        pass
    return titles


def _open_ui(url: str, edge: Path) -> None:
    """Open the local UI in a visible new Edge window via ShellExecute."""
    try:
        os.startfile(
            str(edge),
            arguments=f'--new-window {url}',
        )
        return
    except Exception:
        pass
    try:
        os.startfile(url)  # type: ignore[attr-defined]
    except Exception:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass


def _copy_to_clipboard(text: str) -> bool:
    """Best-effort copy of the local URL to the Windows clipboard."""
    try:
        k32 = ctypes.windll.kernel32
        u32 = ctypes.windll.user32
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u32.OpenClipboard.argtypes = [ctypes.c_void_p]
        u32.SetClipboardData.restype = ctypes.c_void_p
        u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        if not u32.OpenClipboard(None):
            return False
        try:
            u32.EmptyClipboard()
            data = (text + "\0").encode("utf-16-le")
            handle = k32.GlobalAlloc(0x0002, len(data))
            if not handle:
                return False
            ptr = k32.GlobalLock(handle)
            ctypes.memmove(ptr, data, len(data))
            k32.GlobalUnlock(handle)
            u32.SetClipboardData(13, handle)  # CF_UNICODETEXT
            return True
        finally:
            u32.CloseClipboard()
    except Exception:
        return False


def _show_url_fallback(url: str, service: Stage5Service) -> None:
    """Fallback: show the local URL in a native popup (also copied) so the
    user can paste it into a browser if no window could be opened automatically.
    """
    copied = _copy_to_clipboard(url)
    service._log("app", f"弹出网址告知弹窗（剪贴板={'已复制' if copied else '复制失败'}）：{url}")
    text = (
        "Bubble 界面没有自动弹出。\n\n"
        "请把下面网址粘贴到浏览器地址栏打开（已尝试复制到剪贴板）：\n\n"
        f"{url}\n\n"
        "打开后即可使用；点击“确定”后 Bubble 会继续在后台运行。\n"
        "要退出请点界面右上角“退出 Bubble”，或再次双击 exe 重新弹出。"
    )
    try:
        ctypes.windll.user32.MessageBoxW(
            0, text, "Bubble v0.1 — 打开界面", 0x40 | 0x40000 | 0x10000
        )
    except Exception:
        pass
    service._log("app", "网址告知弹窗已关闭")


class Api:
    def __init__(self, service: Stage5Service):
        self.service = service

    def state(self) -> dict[str, Any]:
        return self.service.state()

    def bootstrap(self) -> dict[str, Any]:
        return self.service.bootstrap()

    def run_simulation(self, date: str | None = None) -> dict[str, Any]:
        return self.service.run_simulation(date)

    def import_stage_text(self, text: str, filename: str = "import.stage.json", overwrite: bool | str = False) -> dict[str, Any]:
        if isinstance(overwrite, str):
            overwrite = overwrite.lower() in ("1", "true", "yes")
        return self.service.import_stage_text(text, filename, overwrite=bool(overwrite))

    def manual_approve(self, stage_id: str, reason: str) -> dict[str, Any]:
        return self.service.manual_approve(stage_id, reason)

    def delete_stage(self, stage_id: str) -> dict[str, Any]:
        return self.service.delete_stage(stage_id)

    def research_ide_state(self) -> dict[str, Any]:
        return self.service.research_ide_state()

    def research_list(self, rel_dir: str = "") -> dict[str, Any]:
        return self.service.research_list(rel_dir)

    def research_read(self, rel_file: str) -> dict[str, Any]:
        return self.service.research_read(rel_file)

    def research_save(self, rel_file: str, text: str) -> dict[str, Any]:
        return self.service.research_save(rel_file, text)

    def research_run(self, rel_file: str) -> dict[str, Any]:
        return self.service.research_run(rel_file)

    def set_research_project(self, path: str) -> dict[str, Any]:
        return self.service.set_research_project(path)

    def set_research_python(self, path: str) -> dict[str, Any]:
        return self.service.set_research_python(path)

    def manual_real_get(self) -> dict[str, Any]:
        return self.service.manual_real_get()

    def manual_real_summary(self) -> dict[str, Any]:
        return self.service.manual_real_summary()

    def manual_real_save(self, data: dict[str, Any]) -> dict[str, Any]:
        return self.service.manual_real_save(data)

    def manual_real_clear(self) -> dict[str, Any]:
        return self.service.manual_real_clear()

    def xingbuxing_state(self) -> dict[str, Any]:
        return self.service.xingbuxing_state()

    def xingbuxing_start(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.service.xingbuxing_start(config)

    def xingbuxing_status(self, run_id: str) -> dict[str, Any]:
        return self.service.xingbuxing_status(run_id)

    def xingbuxing_data(self, limit: int = 200) -> dict[str, Any]:
        return self.service.xingbuxing_data(limit)

    def xingbuxing_curve(self, rule: str, initial_cash: float | None = None) -> dict[str, Any]:
        return self.service.xingbuxing_curve(rule, initial_cash)

    def promote_stage(self, stage_id: str) -> dict[str, Any]:
        return self.service.promote_stage(stage_id)

    def set_priority(self, stage_id: str, priority: int) -> dict[str, Any]:
        return self.service.set_priority(stage_id, int(priority))

    def set_category(self, stage_id: str, category: str) -> dict[str, Any]:
        return self.service.set_category(stage_id, category)

    def set_initial_cash(self, value: float) -> dict[str, Any]:
        return self.service.set_initial_cash(value)

    def run_research(self, stage_id: str, days: int = 20) -> dict[str, Any]:
        return self.service.run_research(stage_id, int(days))

    def run_local_backtest(self, stage_id: str, start: str, end: str) -> dict[str, Any]:
        return self.service.run_local_backtest(stage_id, start, end)

    def run_local_backtest_multi(self, stage_ids: list[str], start: str, end: str,
                                 weights: list[float] | None = None) -> dict[str, Any]:
        return self.service.run_local_backtest_multi(list(stage_ids), start, end, weights)

    def research_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.service.research_runs(int(limit))

    def chart_data(self, symbol: str = "sh000001", days: int = 60) -> dict[str, Any]:
        return self.service.chart_data(symbol, int(days))

    def set_pool(self, boards: list[str]) -> dict[str, Any]:
        return self.service.set_pool(boards)

    def account(self, kind: str, stage_id: str | None = None) -> dict[str, Any]:
        return self.service.account(kind, stage_id)

    def logs(self, limit: int = 200) -> list[str]:
        return self.service.logs(int(limit))


def _scheduler(service: Stage5Service) -> None:
    while True:
        try:
            auto_run_if_due(service)
        except Exception as exc:  # noqa: BLE001
            service._log("error", f"调度线程异常：{exc}")
        time.sleep(30)


def main() -> None:
    service = Stage5Service()
    service._log("app", f"启动：frozen={getattr(sys, 'frozen', False)} exe={sys.executable} root={service.root}")
    try:
        service.refresh_official_breadth()
    except Exception as exc:  # noqa: BLE001
        service._log("breadth", f"启动刷新官方广度异常：{type(exc).__name__}: {exc}")
    ui = Path(__file__).with_name("ui") / "index.html"
    if not ui.exists():
        raise FileNotFoundError(f"UI 文件缺失：{ui}")
    # Packaged portable build: local-only HTTP bridge + chromeless Edge app
    # window.  This avoids requiring a native WebView2/pythonnet runtime in
    # the distributed exe.  For source runs, pywebview is still available.
    use_edge = getattr(sys, "frozen", False) or os.environ.get("BUBBLE_V01_GUI") == "edge"
    if use_edge:
        # One Bubble instance per data root.  A second double-click used to
        # share the Edge profile and could leave a blank 127.0.0.1 window.
        mutex_name = "BubbleV01_" + hashlib.sha1(str(service.root.resolve()).encode("utf-8")).hexdigest()[:16]
        _k32 = ctypes.windll.kernel32
        _k32.CreateMutexW.restype = ctypes.c_void_p
        _k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        _mutex = _k32.CreateMutexW(None, False, mutex_name)
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            # Second double-click: reopen the already-running server in a
            # browser/app window instead of showing an error.
            edge_candidates = [
                Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            ]
            edge0 = next((p for p in edge_candidates if p.exists()), None)
            url_file = service.root / "server_url.txt"
            reopened = False
            if edge0 is not None and url_file.exists():
                try:
                    old_url = url_file.read_text(encoding="utf-8").strip()
                    import urllib.request
                    with urllib.request.urlopen(old_url, timeout=2) as resp:
                        if resp.status == 200:
                            _open_ui(old_url, edge0)
                            time.sleep(3)
                            if not _bubble_window_titles():
                                _show_url_fallback(old_url, service)
                            reopened = True
                except Exception:
                    reopened = False
            if not reopened:
                ctypes.windll.user32.MessageBoxW(
                    0,
                    "Bubble 已经在运行，但没找到可用的界面地址。\n请先关闭旧 Bubble（任务管理器结束 Bubble.exe），再重新双击。",
                    "Bubble v0.1", 0x40,
                )
            return
        from bubble.stage5.webapp import start_server

        edge_candidates = [
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        ]
        edge = next((p for p in edge_candidates if p.exists()), None)
        if edge is None:
            raise RuntimeError("找不到 Microsoft Edge；请通过源码方式运行或安装 Edge")
        service._log("app", f"Edge 路径：{edge}")
        # Prefer a stable local port so an old tab can reconnect after a
        # restart (ephemeral ports made old tabs fail with "Failed to fetch").
        server = None
        url = ""
        for _port in range(17650, 17660):
            try:
                server, url = start_server(service, ui.parent, port=_port)
                break
            except OSError:
                continue
        if server is None:
            server, url = start_server(service, ui.parent)
        # verify the local server is healthy before opening Edge
        import urllib.request
        for _attempt in range(20):
            try:
                with urllib.request.urlopen(url, timeout=1) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        else:
            server.shutdown()
            raise RuntimeError("本地界面服务启动失败（127.0.0.1 无响应）")
        service._log("app", f"本地界面服务已就绪：{url}")
        # Remember the URL so a second double-click can reopen the same app
        # even if the browser window was closed while Bubble stays in tray-less
        # background.  No custom Edge profile directory is created.
        try:
            (service.root / "server_url.txt").write_text(url, encoding="utf-8")
        except Exception:
            pass
        service._log("app", "打开 Edge 新窗口（默认用户配置 / ShellExecute --new-window）")
        _open_ui(url, edge)
        threading.Thread(target=_scheduler, args=(service,), daemon=True).start()
        # If no app window title appears after a few seconds, also open the
        # system default browser (tab).  The server then stays alive until the
        # user clicks "退出 Bubble" in the UI (or closes Bubble.exe), so a slow
        # browser start or a tab switch never kills the service.
        time.sleep(3)
        if not _bubble_window_titles():
            service._log("app", "Edge 新窗口未出现，尝试用系统默认浏览器打开本地界面")
            try:
                os.startfile(url)  # type: ignore[attr-defined]
            except Exception:
                try:
                    import webbrowser
                    webbrowser.open(url)
                except Exception:
                    pass
            time.sleep(3)
            if not _bubble_window_titles():
                _show_url_fallback(url, service)
            else:
                service._log("app", "默认浏览器窗口已打开")
        else:
            service._log("app", "Edge 新窗口已打开")
        try:
            service._log("app", "Bubble 界面已启动；关闭时请点界面中的“退出 Bubble”，或再次双击 exe 重新打开界面")
            while not service._shutdown_event.wait(1):
                pass
        finally:
            server.shutdown()
            try:
                (service.root / "server_url.txt").unlink(missing_ok=True)
            except Exception:
                pass
        return

    import webview  # lazy import; only needed for source/desktop window
    window = webview.create_window(
        "Bubble v0.1 测试版（模拟盘）", str(ui), js_api=Api(service),
        width=1500, height=950, min_size=(1100, 700), background_color="#0a0f17",
    )
    threading.Thread(target=_scheduler, args=(service,), daemon=True).start()
    webview.start(debug=False)


if __name__ == "__main__":
    main()
