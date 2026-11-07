"""Локальная история: отдельная транзакция для каждого события."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from functools import wraps


def storage_errors(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except sqlite3.Error as exc:
            raise OSError('Не удалось записать или прочитать локальную историю: ' + str(exc)) from exc
    return wrapped


class HistoryStore:
    @storage_errors
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, session TEXT NOT NULL,
                    payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS transfers (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA synchronous=FULL")
        return db

    @storage_errors
    def append(self, session, operation):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO events(session,payload) VALUES (?,?)",
                       (session, json.dumps(operation, ensure_ascii=False)))

    @storage_errors
    def recent(self, limit=500):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT payload FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(row[0]) for row in reversed(rows)]

    @storage_errors
    def save_session(self, session, data):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?)",
                       (session, json.dumps(data, ensure_ascii=False)))

    @storage_errors
    def sessions(self):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT payload FROM sessions ORDER BY rowid DESC").fetchall()
        return [json.loads(row[0]) for row in rows]

    @storage_errors
    def prepare(self, operation, data):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO transfers VALUES (?,?)",
                       (operation, json.dumps(data, ensure_ascii=False)))

    @storage_errors
    def complete(self, operation):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM transfers WHERE id=?", (operation,))

    @storage_errors
    def unfinished(self):
        with closing(self.connect()) as db:
            return [json.loads(r[0]) for r in db.execute("SELECT payload FROM transfers")]
