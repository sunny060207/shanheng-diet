# -*- coding: utf-8 -*-
"""PythonAnywhere WSGI 入口：在后台线程里启动原有 HTTP 服务，再把 WSGI 请求转发过去。

仅用于托管部署（PythonAnywhere）；本地双击 exe/bat 的用法不受影响。
"""
import http.client
import os
import sys
import threading

BASE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(BASE, "app")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

_lock = threading.Lock()
_state = {"server": None, "port": None}


def _ensure_server():
    if _state["server"] is not None:
        return
    with _lock:
        if _state["server"] is not None:
            return
        os.environ.setdefault("DIET_SEED_DEMO", "1")
        from server import create_server  # app/server.py

        db = os.environ.get("DIET_DB") or os.path.join(BASE, "数据", "records.db")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        srv = create_server(0, db_path=db, public=True)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        _state["server"] = srv
        _state["port"] = srv.server_address[1]


def application(environ, start_response):
    _ensure_server()

    method = environ.get("REQUEST_METHOD", "GET")
    path = environ.get("PATH_INFO", "/") or "/"
    query = environ.get("QUERY_STRING", "")
    if query:
        path += "?" + query

    headers = {}
    for key, value in environ.items():
        if key.startswith("HTTP_"):
            headers[key[5:].replace("_", "-")] = value
    if environ.get("CONTENT_TYPE"):
        headers["Content-Type"] = environ["CONTENT_TYPE"]
    if environ.get("CONTENT_LENGTH"):
        headers["Content-Length"] = environ["CONTENT_LENGTH"]
    headers["Host"] = environ.get("HTTP_HOST") or environ.get("SERVER_NAME", "localhost")
    headers["Connection"] = "close"

    body = b""
    if method in ("POST", "PUT", "PATCH"):
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > 0 and environ.get("wsgi.input"):
            body = environ["wsgi.input"].read(length)

    conn = http.client.HTTPConnection("127.0.0.1", _state["port"], timeout=180)
    try:
        conn.request(method, path, body=body if body else None, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = [
            (k, v) for k, v in resp.getheaders()
            if k.lower() not in ("transfer-encoding", "connection", "content-length")
        ]
        resp_headers.append(("Content-Length", str(len(data))))
        start_response("%d %s" % (resp.status, resp.reason), resp_headers)
        return [data]
    finally:
        conn.close()
