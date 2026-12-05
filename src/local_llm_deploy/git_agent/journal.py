"""Durable device-local workspace mappings and operation outcomes."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import time

from ..lifecycle.observe import process_identity, same_identity
from ..lifecycle.types import ProcessIdentity


class Journal:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.home / 'state.sqlite3'
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
                INSERT OR IGNORE INTO metadata VALUES ('schema_version', 1);
                INSERT OR IGNORE INTO metadata VALUES ('sequence', 0);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, attempt INTEGER NOT NULL, job TEXT NOT NULL,
                    state TEXT NOT NULL, process TEXT, intent TEXT, outcome TEXT,
                    reported INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, data TEXT NOT NULL);
            ''')
            if db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0] != 1:
                raise ValueError('Agent 数据库版本不兼容')
        self.path.chmod(0o600)

    def connect(self):
        db = sqlite3.connect(str(self.path), timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=10000')
        return db

    @contextmanager
    def instance(self):
        path = self.home / 'agent.lock'
        with path.open('a+') as handle:
            os.chmod(path, 0o600)
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('该 Agent 已在运行') from None
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def sequence(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE metadata SET value=value+1 WHERE key='sequence'")
            return db.execute("SELECT value FROM metadata WHERE key='sequence'").fetchone()[0]

    def begin(self, job):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job['id'],)).fetchone()
            if row:
                return self.decode(row)
            db.execute('INSERT INTO jobs(id,attempt,job,state,updated) VALUES(?,?,?,?,?)',
                       (job['id'], job['attempt'], json.dumps(job), 'executing', time.time()))
        return None

    def process(self, job_id, pid):
        identity = process_identity(pid) if pid else None
        value = asdict(identity) if identity else None
        # Raw command may contain paths; only identity fields needed for checking survive.
        if value:
            value['command'] = ''
        with self.connect() as db:
            db.execute('UPDATE jobs SET process=?,updated=? WHERE id=?',
                       (json.dumps(value), time.time(), job_id))

    def intent(self, job_id, intent):
        with self.connect() as db:
            db.execute('UPDATE jobs SET intent=?,updated=? WHERE id=?',
                       (json.dumps(intent), time.time(), job_id))

    def finish(self, job_id, status, result=None, error=None):
        outcome = {'status': status, 'result': result or {}}
        if error:
            outcome['error'] = error
        with self.connect() as db:
            db.execute('UPDATE jobs SET state=?,outcome=?,reported=0,updated=? WHERE id=?',
                       ('completed', json.dumps(outcome), time.time(), job_id))
            workspace = (result or {}).get('workspace')
            if workspace and workspace.get('id'):
                db.execute('INSERT OR REPLACE INTO workspaces VALUES (?,?)',
                           (workspace['id'], json.dumps(workspace)))

    def reported(self, job_id):
        with self.connect() as db:
            db.execute('UPDATE jobs SET reported=1 WHERE id=?', (job_id,))

    @staticmethod
    def decode(row):
        value = dict(row)
        for field in ('job', 'process', 'intent', 'outcome'):
            value[field] = json.loads(value[field]) if value[field] else None
        return value

    def pending(self):
        with self.connect() as db:
            return [self.decode(row) for row in db.execute(
                "SELECT * FROM jobs WHERE state='executing' OR reported=0 ORDER BY updated")]

    def uncertain(self, job_id=None):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM jobs WHERE state='completed' ORDER BY updated")
            return [item for item in (self.decode(row) for row in rows)
                    if item['outcome'].get('status') == 'uncertain' and (job_id is None or item['id'] == job_id)]

    def workspaces(self):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT data FROM workspaces')]

    def forget_workspace(self, identifier):
        with self.connect() as db:
            db.execute('DELETE FROM workspaces WHERE id=?', (identifier,))

    @staticmethod
    def process_alive(row):
        identity = row.get('process')
        return bool(identity and same_identity(ProcessIdentity(**identity)))
