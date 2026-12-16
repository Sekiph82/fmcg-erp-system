"""Store-and-forward queue (SQLite file). At-least-once: a message stays until the ERP confirms it (accepted or duplicate).
Message ids are fixed at enqueue time, so a resend after an outage or a crash is dropped by the ERP (INT-115)."""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional


class EdgeBuffer:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS queue(message_id TEXT PRIMARY KEY, body TEXT NOT NULL, created REAL NOT NULL,"
            " attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT);"
            "CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);")
        self.db.commit()

    def put(self, message: Dict[str, Any]) -> bool:
        """Queue a message ({message_id, device_code, readings, events}); False when that id is already queued."""
        cur = self.db.execute("INSERT OR IGNORE INTO queue(message_id, body, created) VALUES (?,?,?)",
                              (message["message_id"], json.dumps(message), time.time()))
        self.db.commit()
        return cur.rowcount == 1

    def peek(self, limit: int) -> List[Dict[str, Any]]:
        rows = self.db.execute("SELECT body FROM queue ORDER BY created, message_id LIMIT ?", (limit,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def ack(self, message_ids: List[str]) -> None:
        self.db.executemany("DELETE FROM queue WHERE message_id=?", [(m,) for m in message_ids])
        self.db.commit()

    def fail(self, message_ids: List[str], error: str) -> None:
        self.db.executemany("UPDATE queue SET attempts=attempts+1, last_error=? WHERE message_id=?",
                            [(error[:300], m) for m in message_ids])
        self.db.commit()

    def size(self) -> int:
        return self.db.execute("SELECT count(*) FROM queue").fetchone()[0]

    def get_state(self, key: str) -> Optional[Any]:
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def set_state(self, key: str, value: Any) -> None:
        self.db.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, json.dumps(value)))
        self.db.commit()

    def close(self) -> None:
        self.db.close()
