"""SQLite storage for notes, tickets, seen-message keys and settings."""
import json
import sqlite3
import threading
import time


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(
                """
                CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS seen (k TEXT PRIMARY KEY, at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
                """
            )
            self.db.commit()

    # ---- notes ----
    def notes(self):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute("SELECT data FROM notes")]

    def note(self, nid):
        with self.lock:
            r = self.db.execute("SELECT data FROM notes WHERE id=?", (nid,)).fetchone()
        return json.loads(r[0]) if r else None

    def put_note(self, n):
        n["updatedAt"] = int(time.time() * 1000)
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO notes VALUES (?,?)", (n["id"], json.dumps(n)))
            self.db.commit()
        return n

    def del_note(self, nid):
        with self.lock:
            self.db.execute("DELETE FROM notes WHERE id=?", (nid,))
            self.db.commit()

    # ---- tickets ----
    def tickets(self):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute("SELECT data FROM tickets")]

    def put_ticket(self, t):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO tickets VALUES (?,?)", (t["id"], json.dumps(t)))
            self.db.commit()

    # ---- seen keys (dedupe) ----
    def unseen(self, keys):
        with self.lock:
            return [k for k in keys if not self.db.execute("SELECT 1 FROM seen WHERE k=?", (k,)).fetchone()]

    def mark_seen(self, keys):
        now = time.time()
        with self.lock:
            self.db.executemany("INSERT OR REPLACE INTO seen VALUES (?,?)", [(k, now) for k in keys])
            self.db.execute("DELETE FROM seen WHERE at < ?", (now - 180 * 86400,))
            self.db.commit()

    # ---- key/value ----
    def get(self, k, default=None):
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def set(self, k, v):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, json.dumps(v)))
            self.db.commit()

    def delete(self, k):
        with self.lock:
            self.db.execute("DELETE FROM kv WHERE k=?", (k,))
            self.db.commit()
