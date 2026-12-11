"""Durable formal assessment storage; Redis remains available for legacy SOPs."""

import json
from pathlib import Path
import sqlite3


class ProfileStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS assessment_profiles (
                owner_id TEXT NOT NULL, session_id TEXT NOT NULL, payload TEXT NOT NULL,
                completed_at TEXT, PRIMARY KEY(owner_id, session_id))''')

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def save(self, owner, session, create=False):
        payload = json.dumps(session, ensure_ascii=False)
        with self.connect() as db:
            if create:
                cursor = db.execute('INSERT OR IGNORE INTO assessment_profiles VALUES (?, ?, ?, ?)',
                                    (owner, session['id'], payload, session.get('completedAt')))
                return bool(cursor.rowcount)
            db.execute('''INSERT INTO assessment_profiles VALUES (?, ?, ?, ?)
                       ON CONFLICT(owner_id, session_id) DO UPDATE
                       SET payload=excluded.payload, completed_at=excluded.completed_at''',
                       (owner, session['id'], payload, session.get('completedAt')))
        return True

    def get(self, owner, session_id):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM assessment_profiles WHERE owner_id=? AND session_id=?',
                             (owner, session_id)).fetchone()
        return json.loads(row[0]) if row else None

    def reports(self, owner):
        with self.connect() as db:
            rows = db.execute('SELECT payload FROM assessment_profiles WHERE owner_id=? AND completed_at IS NOT NULL ORDER BY completed_at DESC', (owner,)).fetchall()
        return [session for row in rows if (session := json.loads(row[0])).get('reports')]
