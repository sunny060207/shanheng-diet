# -*- coding: utf-8 -*-
"""本机使用记录（审计日志）：登录、生成、保存、查看、删除都留痕。

只写本机 SQLite，不上传；每条包含时间、事件类型、简要说明、结果与账号。
按账号隔离查询；旧库自动补 user 列（旧记录 user 为空）。
"""
import sqlite3
import threading
from contextlib import closing
from datetime import datetime

KIND_LABEL = {
    "register": "注册账号",
    "login_ok": "登录成功",
    "login_fail": "登录失败",
    "logout": "退出登录",
    "generate": "生成方案",
    "save": "保存方案",
    "view": "查看方案",
    "delete": "删除方案",
    "password": "修改密码",
    "rename": "修改账号名",
}


class AuditLog:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        with closing(sqlite3.connect(self.db_path, timeout=5)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audit ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " at TEXT NOT NULL,"
                " kind TEXT NOT NULL,"
                " detail TEXT NOT NULL DEFAULT '',"
                " ok INTEGER NOT NULL DEFAULT 1,"
                " user TEXT NOT NULL DEFAULT '')"
            )
            cols = [r[1] for r in conn.execute("PRAGMA table_info(audit)")]
            if "user" not in cols:
                conn.execute(
                    "ALTER TABLE audit ADD COLUMN user TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_at ON audit (at DESC)")

    def write(self, kind, detail="", ok=True, user=""):
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, closing(sqlite3.connect(self.db_path, timeout=5)) as conn, conn:
            conn.execute(
                "INSERT INTO audit (at, kind, detail, ok, user) VALUES (?, ?, ?, ?, ?)",
                (stamp, kind, str(detail)[:200], 1 if ok else 0, str(user or "")[:20]),
            )

    def count(self, user=None):
        if user is None:
            sql, params = "SELECT COUNT(*) FROM audit", ()
        else:
            sql, params = "SELECT COUNT(*) FROM audit WHERE user = ?", (user,)
        with closing(sqlite3.connect(self.db_path, timeout=5)) as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def count_generates_since(self, stamp, user=None):
        """统计某时间点（含）之后成功的生成记录，stamp 形如 YYYY-MM-DD HH:MM:SS。"""
        if user is None:
            sql = ("SELECT COUNT(*) FROM audit "
                   "WHERE kind = 'generate' AND ok = 1 AND at >= ?")
            params = (stamp,)
        else:
            sql = ("SELECT COUNT(*) FROM audit "
                   "WHERE kind = 'generate' AND ok = 1 AND at >= ? AND user = ?")
            params = (stamp, user)
        with closing(sqlite3.connect(self.db_path, timeout=5)) as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def last_generate_at(self, user=None):
        if user is None:
            sql = ("SELECT at FROM audit WHERE kind = 'generate' AND ok = 1 "
                   "ORDER BY id DESC LIMIT 1")
            params = ()
        else:
            sql = ("SELECT at FROM audit WHERE kind = 'generate' AND ok = 1 "
                   "AND user = ? ORDER BY id DESC LIMIT 1")
            params = (user,)
        with closing(sqlite3.connect(self.db_path, timeout=5)) as conn:
            row = conn.execute(sql, params).fetchone()
        return row[0] if row else None

    def recent(self, limit=30, user=None):
        limit = max(1, min(int(limit), 200))
        if user is None:
            sql = "SELECT at, kind, detail, ok, user FROM audit ORDER BY id DESC LIMIT ?"
            params = (limit,)
        else:
            sql = ("SELECT at, kind, detail, ok, user FROM audit "
                   "WHERE user = ? ORDER BY id DESC LIMIT ?")
            params = (user, limit)
        with closing(sqlite3.connect(self.db_path, timeout=5)) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {"at": r[0], "kind": r[1], "label": KIND_LABEL.get(r[1], r[1]),
             "detail": r[2], "ok": bool(r[3]), "user": r[4]}
            for r in rows
        ]

    def rename_user(self, old_username, new_username):
        """账号改名时把历史记录归属一并迁移，返回受影响行数。"""
        with self._lock, closing(sqlite3.connect(self.db_path, timeout=5)) as conn, conn:
            cur = conn.execute(
                "UPDATE audit SET user = ? WHERE user = ?",
                (new_username, old_username))
            return int(cur.rowcount)
