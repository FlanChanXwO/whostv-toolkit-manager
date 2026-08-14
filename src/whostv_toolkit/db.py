import sqlite3
import threading
import time
from contextlib import contextmanager


class AccountDB:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self._init()

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    @contextmanager
    def _tx(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init(self):
        with self._lock, self._tx() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password TEXT NOT NULL,
                    whos_id INTEGER,
                    nickname TEXT,
                    invite_code TEXT,
                    points_balance INTEGER DEFAULT 0,
                    proxy TEXT,
                    status TEXT DEFAULT 'ok',
                    last_signin_at TEXT,
                    last_signin_result TEXT,
                    created_at TEXT DEFAULT (datetime('now'))
                )
            """)

    def add(self, username, password, whos_id=None, nickname=None, invite_code=None,
            points_balance=0, proxy=None):
        with self._lock, self._tx() as conn:
            cur = conn.execute(
                "INSERT OR REPLACE INTO accounts "
                "(username, password, whos_id, nickname, invite_code, points_balance, proxy) "
                "VALUES (?,?,?,?,?,?,?)",
                (username, password, whos_id, nickname, invite_code, points_balance, proxy),
            )
            return cur.lastrowid

    def all(self):
        with self._lock:
            with self._connect() as conn:
                return [dict(r) for r in conn.execute(
                    "SELECT * FROM accounts ORDER BY id").fetchall()]

    def count(self):
        with self._lock:
            with self._connect() as conn:
                return conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]

    def get(self, account_id):
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
                return dict(row) if row else None

    def get_by_username(self, username):
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM accounts WHERE username=?", (username,)).fetchone()
                return dict(row) if row else None

    def random_inviter(self, exclude_username=None):
        with self._lock:
            with self._connect() as conn:
                if exclude_username:
                    rows = conn.execute(
                        "SELECT * FROM accounts WHERE username!=? AND invite_code IS NOT NULL AND invite_code!=''",
                        (exclude_username,)).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM accounts WHERE invite_code IS NOT NULL AND invite_code!=''"
                    ).fetchall()
                if not rows:
                    return None
                import random
                return dict(random.choice(rows))

    def set_proxy(self, account_id, proxy):
        with self._lock, self._tx() as conn:
            conn.execute("UPDATE accounts SET proxy=? WHERE id=?", (proxy, account_id))

    def set_points(self, account_id, points):
        with self._lock, self._tx() as conn:
            conn.execute("UPDATE accounts SET points_balance=? WHERE id=?", (points, account_id))

    def update_after_login(self, account_id, profile):
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE accounts SET whos_id=?, nickname=?, invite_code=?, points_balance=? WHERE id=?",
                (profile.get("id"), profile.get("nickname") or profile.get("username"),
                 profile.get("invite_code"), profile.get("points_balance"), account_id),
            )

    def mark_signin(self, account_id, result_json):
        with self._lock, self._tx() as conn:
            conn.execute(
                "UPDATE accounts SET last_signin_at=?, last_signin_result=? WHERE id=?",
                (time.strftime("%Y-%m-%d %H:%M:%S"), result_json, account_id),
            )

    def mark_status(self, account_id, status):
        with self._lock, self._tx() as conn:
            conn.execute("UPDATE accounts SET status=? WHERE id=?", (status, account_id))
