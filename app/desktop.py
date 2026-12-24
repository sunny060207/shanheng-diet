# -*- coding: utf-8 -*-
"""独立桌面窗口入口，使用系统 Edge WebView2 渲染本机界面。"""
import os
import sys
import threading
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

try:
    from .server import create_server
except ImportError:
    from server import create_server


def persistent_data_dir():
    if getattr(sys, "frozen", False):
        root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        path = root / "ElderDietPlanner"
    else:
        path = ROOT / "数据"
    path.mkdir(parents=True, exist_ok=True)
    return path


def start_local_server():
    db_path = persistent_data_dir() / "records.db"
    server = create_server(port=0, db_path=db_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, thread, f"http://127.0.0.1:{port}/"


def main():
    try:
        import webview
    except ImportError:
        print("缺少桌面窗口组件，请执行：python -m pip install -r requirements-desktop.txt")
        return 1

    server, thread, url = start_local_server()
    window = webview.create_window(
        "老年慢病膳食安排",
        url,
        width=1420,
        height=920,
        min_size=(920, 680),
        background_color="#f3f6f4",
    )

    def stop_server():
        server.shutdown()

    window.events.closed += stop_server
    try:
        webview.start(gui="edgechromium", private_mode=False, debug=False)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
