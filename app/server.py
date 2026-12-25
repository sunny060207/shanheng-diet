# -*- coding: utf-8 -*-
"""本地网页服务：仅监听本机回环地址。"""
import argparse
import json
import os
import re
import sys
import threading
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
if BASE not in sys.path:
    sys.path.insert(0, BASE)

try:
    from . import ai_qa, engine, freeform
    from .audit import AuditLog
    from .auth import AuthError, AuthStore
    from .storage import PlanStore
    from .validation import ValidationError, validate_profile
except ImportError:
    import ai_qa
    import engine
    import freeform
    from audit import AuditLog
    from auth import AuthError, AuthStore
    from storage import PlanStore
    from validation import ValidationError, validate_profile

MAX_BODY = 64 * 1024
DEFAULT_PORT = 8765
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
STATIC_FILES = {
    "/": ("static/index.html", "text/html; charset=utf-8"),
    "/index.html": ("static/index.html", "text/html; charset=utf-8"),
    "/styles.css": ("static/styles.css", "text/css; charset=utf-8"),
    "/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
    "/static/styles.css": ("static/styles.css", "text/css; charset=utf-8"),
    "/static/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
    "/login": ("static/login.html", "text/html; charset=utf-8"),
    "/login.html": ("static/login.html", "text/html; charset=utf-8"),
    "/login.js": ("static/login.js", "text/javascript; charset=utf-8"),
    "/login.css": ("static/login.css", "text/css; charset=utf-8"),
}
PLAN_PATH = re.compile(r"^/api/plans/(\d+)$")
GENERATE_LOCK = threading.Lock()


class RequestProblem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler, store, auth, audit, public=False):
        super().__init__(server_address, handler)
        self.store = store
        self.auth = auth
        self.audit = audit
        self.public = public


class Handler(BaseHTTPRequestHandler):
    server_version = "DietPlanner/3.1"
    sys_version = ""

    COOKIE_NAME = "diet_session"

    def log_message(self, fmt, *args):
        return

    def _cookie_token(self):
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key == self.COOKIE_NAME:
                return value
        return ""

    def _current_user(self):
        return self.server.auth.username_for(self._cookie_token())

    def _authed(self):
        return bool(self._current_user())

    def _require_auth(self):
        if not self._authed():
            raise RequestProblem(401, "请先登录后再使用")

    def _set_session_cookie(self, token, remember=False):
        max_age = 2592000 if remember else 43200
        self._extra_headers.append((
            "Set-Cookie",
            f"{self.COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}",
        ))

    def _clear_session_cookie(self):
        self._extra_headers.append((
            "Set-Cookie",
            f"{self.COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0",
        ))

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        for key, value in self._extra_headers:
            self.send_header(key, value)
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, payload):
        self._send(code, json.dumps(payload, ensure_ascii=False))

    def _host_is_local(self):
        if getattr(self.server, "public", False):
            return True
        host = self.headers.get("Host", "")
        try:
            hostname = urlsplit(f"//{host}").hostname
        except ValueError:
            return False
        return hostname in LOCAL_HOSTS

    @staticmethod
    def _hostname_of(header_value):
        try:
            return urlsplit(f"//{header_value}").hostname
        except ValueError:
            return None

    def _write_request_is_allowed(self):
        if not self._host_is_local():
            return False
        origin = self.headers.get("Origin")
        if origin:
            # 协议无关：只比对主机名（公网 https 经隧道访问时 Origin 是 https）。
            try:
                origin_host = urlsplit(origin).hostname
            except ValueError:
                return False
            request_host = self._hostname_of(self.headers.get("Host", ""))
            if not origin_host or not request_host:
                return False
            if origin_host.lower() != request_host.lower():
                return False
        return self.headers.get("X-Requested-With") == "XMLHttpRequest"

    def _read_json(self):
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            raise RequestProblem(415, "仅接受 JSON 请求")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise RequestProblem(400, "请求长度不正确") from None
        if length <= 0:
            raise RequestProblem(400, "请求内容不能为空")
        if length > MAX_BODY:
            raise RequestProblem(413, "请求内容超过 64 KiB 限制")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RequestProblem(400, "JSON 格式不正确") from None
        if not isinstance(payload, dict):
            raise RequestProblem(400, "请求内容必须是对象")
        return payload

    def _require_write_access(self):
        if not self._write_request_is_allowed():
            raise RequestProblem(403, "拒绝非本机页面发起的写入请求")

    def do_GET(self):
        self._extra_headers = []
        if not self._host_is_local():
            self._json(403, {"ok": False, "error": "仅允许通过本机地址访问"})
            return

        path = urlsplit(self.path).path
        if path == "/api/health":
            self._json(200, {"status": "ok", "version": "3.1", "storage": "local"})
            return
        if path == "/api/session":
            user = self._current_user()
            authed = bool(user)
            self._json(200, {
                "ok": True,
                "authed": authed,
                "initialized": self.server.auth.has_account(),
                "username": user if authed else "",
            })
            return
        if path == "/api/audit":
            user = self._current_user()
            if not user:
                self._json(401, {"ok": False, "error": "请先登录后再使用"})
                return
            query = parse_qs(urlsplit(self.path).query)
            limit = 30
            raw_limit = (query.get("limit") or [""])[0]
            try:
                limit = max(1, min(int(raw_limit), 200))
            except (TypeError, ValueError):
                limit = 30
            self._json(200, {"ok": True,
                             "entries": self.server.audit.recent(limit, user=user)})
            return
        if path == "/api/account":
            user = self._current_user()
            if not user:
                self._json(401, {"ok": False, "error": "请先登录后再使用"})
                return
            self._json(200, {
                "ok": True,
                "username": user,
                "updated_at": self.server.auth.updated_at(user),
                "plans": self.server.store.count(owner=user),
                "events": self.server.audit.count(user=user),
            })
            return
        if path == "/api/library":
            if not self._authed():
                self._json(401, {"ok": False, "error": "请先登录后再使用"})
                return
            foods = engine.load_foods()
            dishes = engine.load_dishes(foods)
            self._json(200, {"ok": True, "foods": foods, "dishes": dishes})
            return
        if path == "/api/ai/status":
            if not self._authed():
                self._json(401, {"ok": False, "error": "请先登录后再使用"})
                return
            self._json(200, {"ok": True, "savable": not getattr(self.server, "public", False),
                             **ai_qa.status()})
            return
        if path == "/api/overview":
            user = self._current_user()
            if not user:
                self._json(401, {"ok": False, "error": "请先登录后再使用"})
                return
            now = datetime.now().astimezone()
            since = now - timedelta(days=7)
            self._json(200, {
                "ok": True,
                "username": user,
                "plans": self.server.store.count(owner=user),
                "plans_7d": self.server.store.count_since(
                    since.isoformat(timespec="seconds"), owner=user),
                "generates_7d": self.server.audit.count_generates_since(
                    since.strftime("%Y-%m-%d %H:%M:%S"), user=user),
                "last_plan": self.server.store.latest(owner=user),
                "last_generate_at": self.server.audit.last_generate_at(user=user),
            })
            return
        if path == "/api/plans":
            user = self._current_user()
            if not user:
                self._json(401, {"ok": False, "error": "请先登录后再使用"})
                return
            self._json(200, {"ok": True, "plans": self.server.store.list(owner=user)})
            return
        match = PLAN_PATH.match(path)
        user = self._current_user()
        if match and not user:
            self._json(401, {"ok": False, "error": "请先登录后再使用"})
            return
        if match:
            saved = self.server.store.get(int(match.group(1)), owner=user)
            if saved is not None:
                self.server.audit.write(
                    "view", f"方案 #{match.group(1)}", user=user)
            if saved is None:
                self._json(404, {"ok": False, "error": "方案不存在或已删除"})
            else:
                self._json(200, {"ok": True, "saved": saved})
            return
        if path in STATIC_FILES:
            filename, ctype = STATIC_FILES[path]
            try:
                with open(Path(BASE) / filename, encoding="utf-8") as handle:
                    self._send(200, handle.read(), ctype)
            except OSError:
                self._json(404, {"ok": False, "error": "页面文件不存在"})
            return
        self._json(404, {"ok": False, "error": "页面不存在"})

    def do_POST(self):
        self._extra_headers = []
        path = urlsplit(self.path).path
        if path not in ("/api/generate", "/api/plans", "/api/login", "/api/logout",
                        "/api/register", "/api/account/username",
                        "/api/account/password", "/api/ai/chat", "/api/ai/config"):
            self._json(404, {"ok": False, "error": "接口不存在"})
            return

        try:
            self._require_write_access()
            payload = self._read_json()
            if path == "/api/login":
                self._login(payload)
                return
            if path == "/api/register":
                self._register(payload)
                return
            if path == "/api/logout":
                self._logout()
                return
            self._require_auth()
            if path == "/api/account/username":
                self._change_username(payload)
            elif path == "/api/account/password":
                self._change_password(payload)
            elif path == "/api/generate":
                self._generate(payload)
            elif path == "/api/ai/chat":
                self._ai_chat(payload)
            elif path == "/api/ai/config":
                self._ai_config(payload)
            else:
                self._save_plan(payload)
        except RequestProblem as exc:
            self._json(exc.status, {"ok": False, "error": exc.message})
        except Exception:
            self._json(500, {"ok": False, "error": "服务处理失败，请查看启动窗口"})

    def _login(self, payload):
        username = (payload.get("username") or "").strip()
        password = payload.get("password")
        remember = payload.get("remember") is True
        if not self.server.auth.has_account():
            # 首次使用：库里一个账号都没有时仍自动注册（兼容旧行为）
            try:
                self.server.auth.register(username, password)
            except AuthError as exc:
                self.server.audit.write(
                    "login_fail", str(exc)[:40], ok=False, user=username[:20])
                self._json(400, {"ok": False, "error": str(exc)})
                return
            token = self.server.auth.issue(username, remember=remember)
            self._set_session_cookie(token, remember=remember)
            self.server.audit.write(
                "register", f"注册账号 {username}", user=username)
            self.server.audit.write(
                "login_ok", f"账号 {username} 首次登录", user=username)
            self._json(200, {"ok": True, "initialized": True, "authed": True,
                             "username": username})
            return
        if not username:
            self._json(400, {"ok": False, "error": "请输入账号"})
            return
        try:
            ok = self.server.auth.verify(username, password)
        except AuthError as exc:
            self.server.audit.write(
                "login_fail", str(exc)[:40], ok=False, user=username[:20])
            self._json(400, {"ok": False, "error": str(exc)})
            return
        if not ok:
            self.server.audit.write(
                "login_fail", f"账号 {username[:20]} 密码或账号错误",
                ok=False, user=username[:20])
            self._json(401, {"ok": False, "error": "账号或密码不正确"})
            return
        token = self.server.auth.issue(username, remember=remember)
        self._set_session_cookie(token, remember=remember)
        self.server.audit.write("login_ok", f"账号 {username} 登录", user=username)
        self._json(200, {"ok": True, "initialized": True, "authed": True,
                         "username": username})

    def _register(self, payload):
        username = (payload.get("username") or "").strip()
        password = payload.get("password")
        remember = payload.get("remember") is True
        try:
            self.server.auth.register(username, password)
        except AuthError as exc:
            self.server.audit.write(
                "register", f"注册失败：{exc}", ok=False, user=username[:20])
            self._json(400, {"ok": False, "error": str(exc)})
            return
        token = self.server.auth.issue(username, remember=remember)
        self._set_session_cookie(token, remember=remember)
        self.server.audit.write("register", f"注册账号 {username}", user=username)
        self.server.audit.write("login_ok", f"账号 {username} 注册后登录", user=username)
        self._json(200, {"ok": True, "initialized": True, "authed": True,
                         "username": username})

    def _change_username(self, payload):
        password = payload.get("password")
        new_username = (payload.get("username") or "").strip()
        current = self._current_user()
        old_username = current
        try:
            if not self.server.auth.verify(current, password):
                self.server.audit.write(
                    "rename", "密码不正确", ok=False, user=current)
                self._json(401, {"ok": False, "error": "密码不正确"})
                return
        except AuthError as exc:
            self.server.audit.write("rename", str(exc)[:40], ok=False, user=current)
            self._json(401, {"ok": False, "error": str(exc)})
            return
        try:
            new_username = self.server.auth.rename(new_username, current)
        except AuthError as exc:
            self.server.audit.write("rename", str(exc)[:40], ok=False, user=current)
            self._json(400, {"ok": False, "error": str(exc)})
            return
        # 账号改名后，方案与历史记录仍归这个账号所有
        self.server.store.rename_owner(old_username, new_username)
        self.server.audit.rename_user(old_username, new_username)
        self.server.audit.write(
            "rename", f"账号 {old_username} 改为 {new_username}", user=new_username)
        self._json(200, {"ok": True, "username": new_username})

    def _change_password(self, payload):
        old_password = payload.get("old_password")
        new_password = payload.get("new_password")
        current = self._current_user()
        try:
            if not self.server.auth.verify(current, old_password):
                self.server.audit.write(
                    "password", "原密码不正确", ok=False, user=current)
                self._json(401, {"ok": False, "error": "原密码不正确"})
                return
        except AuthError as exc:
            self.server.audit.write("password", str(exc)[:40], ok=False, user=current)
            self._json(401, {"ok": False, "error": str(exc)})
            return
        try:
            self.server.auth.set_password(new_password, current)
        except AuthError as exc:
            self.server.audit.write("password", str(exc)[:40], ok=False, user=current)
            self._json(400, {"ok": False, "error": str(exc)})
            return
        self.server.auth.revoke_all(current)
        token = self.server.auth.issue(current)
        self._set_session_cookie(token)
        self.server.audit.write("password", "修改登录密码", user=current)
        self._json(200, {"ok": True})

    def _logout(self):
        current = self._current_user()
        self.server.audit.write("logout", "主动退出", user=current)
        self.server.auth.revoke(self._cookie_token())
        self._clear_session_cookie()
        self._json(200, {"ok": True, "authed": False})

    def _ai_chat(self, payload):
        question = payload.get("question")
        if not isinstance(question, str) or not question.strip():
            self._json(400, {"ok": False, "error": "请输入问题"})
            return
        mode = payload.get("mode", "kb")
        if mode not in ("kb", "web"):
            self._json(400, {"ok": False, "error": "问答模式不正确"})
            return
        result = ai_qa.ask(question, mode=mode)
        self._json(200 if result.get("ok") else 502, result)

    def _ai_config(self, payload):
        if getattr(self.server, "public", False):
            self._json(403, {"ok": False, "error": "公网演示环境不允许在页面中保存 API Key"})
            return
        api_key = payload.get("api_key")
        model = payload.get("model")
        if api_key is not None and not isinstance(api_key, str):
            self._json(400, {"ok": False, "error": "API Key 格式不正确"})
            return
        if model is not None and not isinstance(model, str):
            self._json(400, {"ok": False, "error": "模型名称格式不正确"})
            return
        try:
            ai_qa.save_config(api_key or "", model or "")
        except Exception as exc:
            self._json(500, {"ok": False, "error": f"保存配置失败：{str(exc)[:80]}"})
            return
        self._json(200, {"ok": True, **ai_qa.status()})

    def _generate(self, payload):
        current = self._current_user()
        parsed_info = None
        case_text = payload.get("case_text")
        if isinstance(case_text, str) and case_text.strip():
            try:
                profile, applied, missing = freeform.parse_case_text(case_text)
            except ValueError as exc:
                self._json(422, {"ok": False, "invalid": True, "field": "case_text",
                                 "error": f"无法解析粘贴内容：{exc}"})
                return
            payload = profile
            parsed_info = {"applied": applied, "missing": missing,
                           "diseases": profile["diseases"], "conditions": profile["conditions"]}
        if not GENERATE_LOCK.acquire(blocking=False):
            self._json(429, {"ok": False, "error": "正在计算上一份方案，请稍后再试"})
            return
        try:
            recent = {"hard": [], "soft": {}}
            if current:
                try:
                    recent = self.server.store.recent_dish_history(owner=current, days=7)
                except Exception:
                    recent = {"hard": [], "soft": {}}
            result = engine.generate(payload, recent=recent)
        finally:
            GENERATE_LOCK.release()
        if isinstance(result, dict):
            if result.get("ok"):
                diseases = ",".join(parsed_info["diseases"]) if parsed_info else "表单录入"
                self.server.audit.write(
                    "generate", f"档案={diseases}；餐次={len(result.get('plan', []))}",
                    user=current)
            else:
                self.server.audit.write(
                    "generate", f"失败：{result.get('error', '')[:60]}",
                    ok=False, user=current)
        if parsed_info and isinstance(result, dict):
            result["parsed"] = parsed_info
        self._json(200 if result.get("ok") else 422, result)

    def _save_plan(self, payload):
        current = self._current_user()
        profile = payload.get("profile")
        if not isinstance(profile, dict):
            self._json(400, {"ok": False, "error": "缺少患者档案"})
            return
        try:
            normalized = validate_profile(profile)
        except ValidationError as exc:
            self._json(422, {
                "ok": False,
                "invalid": True,
                "field": exc.field,
                "error": str(exc),
            })
            return
        if not GENERATE_LOCK.acquire(blocking=False):
            self._json(429, {"ok": False, "error": "正在计算上一份方案，请稍后再试"})
            return
        try:
            recent = {"hard": [], "soft": {}}
            if current:
                try:
                    recent = self.server.store.recent_dish_history(owner=current, days=7)
                except Exception:
                    recent = {"hard": [], "soft": {}}
            result = engine.generate(normalized, recent=recent)
        finally:
            GENERATE_LOCK.release()
        if not result.get("ok"):
            self._json(422, result)
            return
        plan_id = self.server.store.save(normalized, result, owner=current)
        self.server.audit.write("save", f"方案 #{plan_id}", user=current)
        self._json(201, {"ok": True, "id": plan_id,
                         "saved": self.server.store.get(plan_id, owner=current)})

    def do_DELETE(self):
        self._extra_headers = []
        match = PLAN_PATH.match(urlsplit(self.path).path)
        if not match:
            self._json(404, {"ok": False, "error": "接口不存在"})
            return
        try:
            self._require_write_access()
            self._require_auth()
        except RequestProblem as exc:
            self._json(exc.status, {"ok": False, "error": exc.message})
            return
        current = self._current_user()
        deleted = self.server.store.delete(int(match.group(1)), owner=current)
        if deleted:
            self.server.audit.write(
                "delete", f"方案 #{match.group(1)}", user=current)
        self._json(200 if deleted else 404, {
            "ok": deleted,
            "error": "" if deleted else "方案不存在或已删除",
        })


def create_server(port=0, db_path=None, public=False, host="127.0.0.1"):
    path = Path(db_path) if db_path else Path(ROOT) / "数据" / "records.db"
    if public:
        ai_qa.CONFIG_PATH = str(Path(path).with_name("ai_config.json"))
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        cfg_dir = Path(os.environ["LOCALAPPDATA"]) / "ElderDietPlanner"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        ai_qa.CONFIG_PATH = str(cfg_dir / "ai_config.json")
    else:
        ai_qa.CONFIG_PATH = str(Path(path).with_name("ai_config.json"))
    store = PlanStore(path)
    audit = AuditLog(path)
    auth = AuthStore(Path(path).with_name("auth.db"))
    if os.environ.get("DIET_SEED_DEMO", "") == "1":
        try:
            auth.register("演示", "demo123456")
        except AuthError:
            pass
    return AppServer((host, int(port)), Handler, store, auth, audit,
                     public=public)


def main():
    parser = argparse.ArgumentParser(description="老年慢病膳食安排系统")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--public", action="store_true",
                        help="公网模式：允许非本机 Host 访问（配合 cloudflared 等隧道使用，仅用于演示）")
    parser.add_argument("--db", default=None,
                        help="数据库路径（默认 数据/records.db）")
    parser.add_argument("--host", default="127.0.0.1",
                        help="监听地址（容器部署用 0.0.0.0）")
    args = parser.parse_args()
    public = args.public or os.environ.get("DIET_PUBLIC", "") == "1"

    server = None
    selected_port = args.port
    for selected_port in range(args.port, args.port + 10):
        try:
            server = create_server(selected_port, db_path=args.db, public=public, host=args.host)
            break
        except OSError:
            continue
    if server is None:
        print("启动失败：附近端口均被占用，请关闭其他实例后重试。")
        return 1

    url = f"http://127.0.0.1:{selected_port}/"
    print("=" * 56)
    print("  老年慢病膳食安排系统已启动")
    print(f"  本机访问：{url}")
    if public:
        print("  公网模式：允许非本机 Host 访问")
        print("  仅用于演示：请勿在公网暴露默认密码或敏感健康数据")
    print("  数据只保存在本机，关闭窗口即退出")
    print("=" * 56)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
