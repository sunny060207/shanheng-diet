# -*- coding: utf-8 -*-
"""本机 SQLite 方案存储（按 owner 账号隔离）。"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path


class PlanStore:
    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _initialize(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS plans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    profile_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    owner TEXT NOT NULL DEFAULT ''
                )
            """)
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(plans)")]
            if "owner" not in cols:
                conn.execute(
                    "ALTER TABLE plans ADD COLUMN owner TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def _owner_clause(owner, prefix="WHERE"):
        if owner is None:
            return "", ()
        return f" {prefix} owner = ?", (owner,)

    def save(self, profile, result, owner=""):
        created_at = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO plans(name, created_at, profile_json, result_json, owner) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    profile.get("name", "未命名"),
                    created_at,
                    json.dumps(profile, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    owner,
                ),
            )
            return int(cur.lastrowid)

    def count(self, owner=None):
        clause, params = self._owner_clause(owner)
        with self._connect() as conn:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM plans{clause}", params).fetchone()[0])

    def count_since(self, created_at_iso, owner=None):
        """统计 created_at（ISO 字符串）不早于给定时间的方案数。"""
        if owner is None:
            sql = "SELECT COUNT(*) FROM plans WHERE created_at >= ?"
            params = (created_at_iso,)
        else:
            sql = "SELECT COUNT(*) FROM plans WHERE created_at >= ? AND owner = ?"
            params = (created_at_iso, owner)
        with self._connect() as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def latest(self, owner=None):
        if owner is None:
            sql = "SELECT name, created_at FROM plans ORDER BY id DESC LIMIT 1"
            params = ()
        else:
            sql = ("SELECT name, created_at FROM plans WHERE owner = ? "
                   "ORDER BY id DESC LIMIT 1")
            params = (owner,)
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return {"name": row["name"], "created_at": row["created_at"]} if row else None

    def list(self, owner=None):
        if owner is None:
            sql = ("SELECT id, name, created_at, profile_json FROM plans "
                   "ORDER BY id DESC LIMIT 30")
            params = ()
        else:
            sql = ("SELECT id, name, created_at, profile_json FROM plans "
                   "WHERE owner = ? ORDER BY id DESC LIMIT 30")
            params = (owner,)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        items = []
        for row in rows:
            item = {"id": row["id"], "name": row["name"], "created_at": row["created_at"]}
            try:
                profile = json.loads(row["profile_json"] or "{}")
            except (ValueError, TypeError):
                profile = {}
            item["diseases"] = profile.get("diseases") or []
            item["kcal"] = profile.get("kcal")
            items.append(item)
        return items

    def get(self, plan_id, owner=None):
        if owner is None:
            sql = ("SELECT id, name, created_at, profile_json, result_json "
                   "FROM plans WHERE id = ?")
            params = (int(plan_id),)
        else:
            sql = ("SELECT id, name, created_at, profile_json, result_json "
                   "FROM plans WHERE id = ? AND owner = ?")
            params = (int(plan_id), owner)
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "name": row["name"],
            "created_at": row["created_at"],
            "profile": json.loads(row["profile_json"]),
            "result": json.loads(row["result_json"]),
        }

    def delete(self, plan_id, owner=None):
        if owner is None:
            sql = "DELETE FROM plans WHERE id = ?"
            params = (int(plan_id),)
        else:
            sql = "DELETE FROM plans WHERE id = ? AND owner = ?"
            params = (int(plan_id), owner)
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount > 0

    def rename_owner(self, old_owner, new_owner):
        """账号改名时把方案归属一并迁移，返回受影响行数。"""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE plans SET owner = ? WHERE owner = ?", (new_owner, old_owner))
            return int(cur.rowcount)
