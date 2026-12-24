# -*- coding: utf-8 -*-
"""多账号鉴权：账号 + 密码，可随时注册新账号。

- 密码使用 PBKDF2-HMAC-SHA256（20 万次迭代、16 字节随机盐）存进 SQLite，库里不存明文。
- 会话令牌为 32 字节随机数，默认只存在内存（12 小时）；勾选“记住我”时同时把令牌哈希存进
  SQLite 的 sessions 表（30 天），程序重启后仍然有效。浏览器用 HttpOnly + SameSite=Strict Cookie 携带。
- 连续失败 5 次锁 5 分钟（按账号分别计数，一个账号输错不影响其他账号）。
- 账号表从旧版单账号结构（id CHECK(id=1)）自动迁移；会话记录各自绑定 username。
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone

PBKDF2_ROUNDS = 200_000
SESSION_TTL = 12 * 3600
REMEMBER_TTL = 30 * 24 * 3600
REMEMBER_MEMORY_TTL = 10 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 300
MIN_PASSWORD_LEN = 6
MAX_PASSWORD_LEN = 128
USERNAME_RE = re.compile(r"^[0-9A-Za-z_\u4e00-\u9fa5]{2,20}$")

_AUTH_DDL = (
    "CREATE TABLE IF NOT EXISTS auth ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " username TEXT NOT NULL UNIQUE,"
    " salt TEXT NOT NULL,"
    " digest TEXT NOT NULL,"
    " rounds INTEGER NOT NULL,"
    " updated_at TEXT NOT NULL)"
)
_SESSIONS_DDL = (
    "CREATE TABLE IF NOT EXISTS sessions ("
    " token_hash TEXT PRIMARY KEY,"
    " exp INTEGER NOT NULL,"
    " created_at TEXT NOT NULL,"
    " username TEXT NOT NULL DEFAULT '')"
)


class AuthError(ValueError):
    pass


class AuthStore:
    def __init__(self, db_path):
        self.db_path = os.fspath(db_path)
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._sessions = {}          # token -> (expiry, username)
        self._failures = {}          # username -> [failure timestamps]
        self._locked_until = {}      # username -> unlock timestamp
        self._init_table()

    # ---------- 存储 ----------
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _open(self):
        return closing(self._connect())

    def _init_table(self):
        with self._open() as conn, conn:
            self._migrate_auth(conn)
            # “记住我”的持久会话（只存令牌的 sha256，不存明文令牌）
            conn.execute(_SESSIONS_DDL)
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(sessions)")]
            if "username" not in cols:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN username TEXT NOT NULL DEFAULT ''")

    def _migrate_auth(self, conn):
        """旧版 auth 表（id CHECK(id=1)、无 AUTOINCREMENT/UNIQUE）自动迁移为多账号表。"""
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'auth'").fetchone()
        if row is None:
            conn.execute(_AUTH_DDL)
            return
        sql = (row["sql"] or "").upper()
        if "AUTOINCREMENT" in sql and "UNIQUE" in sql:
            return
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(auth)")]
        has_username = "username" in cols
        conn.execute("ALTER TABLE auth RENAME TO auth_legacy")
        conn.execute(_AUTH_DDL)
        username_expr = (
            "COALESCE(NULLIF(TRIM(username), ''), 'admin')" if has_username else "'admin'")
        conn.execute(
            "INSERT INTO auth (id, username, salt, digest, rounds, updated_at) "
            f"SELECT id, {username_expr}, salt, digest, rounds, updated_at FROM auth_legacy")
        conn.execute("DROP TABLE auth_legacy")

    @staticmethod
    def _hash_token(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _clean_username(username):
        username = username.strip() if isinstance(username, str) else ""
        if not USERNAME_RE.match(username):
            raise AuthError("账号需为 2–20 位中文、字母、数字或下划线")
        return username

    @staticmethod
    def _check_password(password):
        if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
            raise AuthError(f"密码至少 {MIN_PASSWORD_LEN} 位")
        if len(password) > MAX_PASSWORD_LEN:
            raise AuthError("密码过长")

    @staticmethod
    def _now_iso():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def has_account(self):
        with self._open() as conn:
            return conn.execute("SELECT 1 FROM auth LIMIT 1").fetchone() is not None

    # 兼容旧名字
    def has_password(self):
        return self.has_account()

    def username(self):
        """最早注册的账号名（兼容旧版单账号调用）。"""
        with self._open() as conn:
            row = conn.execute(
                "SELECT username FROM auth ORDER BY id ASC LIMIT 1").fetchone()
        return row["username"] if row else ""

    def usernames(self):
        with self._open() as conn:
            rows = conn.execute("SELECT username FROM auth ORDER BY id ASC").fetchall()
        return [r["username"] for r in rows]

    def updated_at(self, username=None):
        if username is None:
            username = self.username()
        if not username:
            return ""
        with self._open() as conn:
            row = conn.execute(
                "SELECT updated_at FROM auth WHERE username = ?", (username,)).fetchone()
        return row["updated_at"] if row else ""

    def register(self, username, password):
        username = self._clean_username(username)
        self._check_password(password)
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
        with self._lock, self._open() as conn, conn:
            exists = conn.execute(
                "SELECT 1 FROM auth WHERE username = ?", (username,)).fetchone()
            if exists is not None:
                raise AuthError("该账号已被注册")
            conn.execute(
                "INSERT INTO auth (username, salt, digest, rounds, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (username, salt.hex(), digest.hex(), PBKDF2_ROUNDS, self._now_iso()),
            )
        self.revoke_all(username)

    def rename(self, new_username, old_username=None):
        """改账号名；不改密码，同时把会话里的账号名一并改掉（会话不失效）。"""
        new_username = self._clean_username(new_username)
        if old_username is None:
            old_username = self.username()
        old_username = old_username.strip() if isinstance(old_username, str) else ""
        with self._lock, self._open() as conn, conn:
            if not old_username:
                raise AuthError("尚未注册账号")
            old_row = conn.execute(
                "SELECT 1 FROM auth WHERE username = ?", (old_username,)).fetchone()
            if old_row is None:
                raise AuthError("尚未注册账号")
            if new_username != old_username:
                dup = conn.execute(
                    "SELECT 1 FROM auth WHERE username = ?", (new_username,)).fetchone()
                if dup is not None:
                    raise AuthError("该账号名已被使用")
                conn.execute(
                    "UPDATE auth SET username = ? WHERE username = ?",
                    (new_username, old_username))
                conn.execute(
                    "UPDATE sessions SET username = ? WHERE username = ?",
                    (new_username, old_username))
            for token, (expiry, name) in list(self._sessions.items()):
                if name == old_username:
                    self._sessions[token] = (expiry, new_username)
        return new_username

    # 兼容旧接口：set_password 只改密码、保留账号；没有账号时创建
    def set_password(self, password, username=None):
        if username is None:
            username = self.username() or "admin"
        username = self._clean_username(username)
        self._check_password(password)
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
        stamp = self._now_iso()
        with self._lock, self._open() as conn, conn:
            exists = conn.execute(
                "SELECT 1 FROM auth WHERE username = ?", (username,)).fetchone()
            if exists is None:
                conn.execute(
                    "INSERT INTO auth (username, salt, digest, rounds, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (username, salt.hex(), digest.hex(), PBKDF2_ROUNDS, stamp),
                )
            else:
                conn.execute(
                    "UPDATE auth SET salt = ?, digest = ?, rounds = ?, updated_at = ? "
                    "WHERE username = ?",
                    (salt.hex(), digest.hex(), PBKDF2_ROUNDS, stamp, username),
                )
        self.revoke_all(username)

    # ---------- 登录校验 ----------
    def _record_failure(self, username):
        """需在持锁状态下调用；达到次数后抛出锁定异常。"""
        now = time.time()
        fails = [t for t in self._failures.get(username, []) if now - t < LOCK_SECONDS]
        fails.append(now)
        if len(fails) >= MAX_FAILURES:
            self._locked_until[username] = now + LOCK_SECONDS
            self._failures[username] = []
            raise AuthError("尝试次数过多，账号已锁定 5 分钟")
        self._failures[username] = fails

    def verify(self, username, password=None):
        if password is None:          # 旧调用方式 verify(password)
            password = username
            username = self.username()
        username = username.strip() if isinstance(username, str) else ""
        if not isinstance(password, str):
            raise AuthError("密码格式不正确")
        now = time.time()
        with self._lock:
            until = self._locked_until.get(username, 0.0)
            if now < until:
                wait = int(until - now)
                raise AuthError(f"尝试次数过多，请 {max(wait, 1)} 秒后再试")
        with self._open() as conn:
            row = conn.execute(
                "SELECT username, salt, digest, rounds FROM auth WHERE username = ?",
                (username,)).fetchone()
        if row is None:
            with self._lock:
                self._record_failure(username)
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(row["salt"]), int(row["rounds"]))
        same_pass = hmac.compare_digest(digest.hex(), row["digest"])
        if same_pass:
            with self._lock:
                self._failures.pop(username, None)
                self._locked_until.pop(username, None)
            return True
        with self._lock:
            self._record_failure(username)
        return False

    # ---------- 会话 ----------
    def issue(self, username=None, remember=False):
        if username is None:
            username = self.username()
        else:
            username = username.strip() if isinstance(username, str) else ""
        token = secrets.token_urlsafe(32)
        now = time.time()
        mem_ttl = REMEMBER_MEMORY_TTL if remember else SESSION_TTL
        with self._lock:
            self._sessions = {
                k: v for k, v in self._sessions.items() if v[0] > now}
            self._sessions[token] = (now + mem_ttl, username)
        if remember:
            with self._open() as conn, conn:
                conn.execute("DELETE FROM sessions WHERE exp <= ?", (int(now),))
                conn.execute(
                    "INSERT OR REPLACE INTO sessions "
                    "(token_hash, exp, created_at, username) VALUES (?, ?, ?, ?)",
                    (self._hash_token(token), int(now + REMEMBER_TTL),
                     datetime.now(timezone.utc).isoformat(timespec="seconds"), username),
                )
        return token

    def check(self, token):
        if not token:
            return False
        now = time.time()
        with self._lock:
            entry = self._sessions.get(token)
            if entry is not None:
                if entry[0] > now:
                    return True
                self._sessions.pop(token, None)
        token_hash = self._hash_token(token)
        with self._open() as conn, conn:
            row = conn.execute(
                "SELECT exp FROM sessions WHERE token_hash = ?", (token_hash,)).fetchone()
            if row is None:
                return False
            if int(row["exp"]) > now:
                return True
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        return False

    def username_for(self, token):
        """返回会话对应的账号名；无会话或已过期返回 ''（过期行顺手删除）。"""
        if not token:
            return ""
        now = time.time()
        with self._lock:
            entry = self._sessions.get(token)
            if entry is not None:
                if entry[0] > now:
                    return entry[1]
                self._sessions.pop(token, None)
        token_hash = self._hash_token(token)
        with self._open() as conn, conn:
            row = conn.execute(
                "SELECT exp, username FROM sessions WHERE token_hash = ?",
                (token_hash,)).fetchone()
            if row is None:
                return ""
            if int(row["exp"]) > now:
                return row["username"]
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        return ""

    def revoke(self, token):
        if not token:
            return
        with self._lock:
            self._sessions.pop(token, None)
        with self._open() as conn, conn:
            conn.execute(
                "DELETE FROM sessions WHERE token_hash = ?", (self._hash_token(token),))

    def revoke_all(self, username=None):
        """username 为 None 时清空全部会话；否则只清该账号的会话。"""
        with self._lock:
            if username is None:
                self._sessions.clear()
            else:
                self._sessions = {
                    k: v for k, v in self._sessions.items() if v[1] != username}
        with self._open() as conn, conn:
            if username is None:
                conn.execute("DELETE FROM sessions")
            else:
                conn.execute(
                    "DELETE FROM sessions WHERE username = ?", (username,))
