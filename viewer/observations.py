import sqlite3
from dataclasses import dataclass

from slide.grid import Cell


@dataclass(frozen=True, slots=True)
class Observation:
    sequence: int
    center: Cell
    request_id: str
    axis: str
    version: str | None = None

    def payload(self) -> dict:
        result = {'sequence': self.sequence, 'center': list(self.center),
                  'request_id': self.request_id, 'axis': self.axis}
        # Ordinary sessions keep the original four-field walk entry.
        if self.version is not None:
            result['version'] = self.version
        return result


def init_observations(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS observations (
            session TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            x INTEGER NOT NULL,
            y INTEGER NOT NULL,
            request_id TEXT NOT NULL,
            axis TEXT NOT NULL CHECK (axis IN ('x', 'y')),
            version TEXT,
            PRIMARY KEY (session, sequence),
            FOREIGN KEY (session, request_id) REFERENCES actual_starts(session, request_id)
        )
    ''')
    columns = {row['name'] for row in db.execute('PRAGMA table_info(observations)')}
    if 'version' not in columns:
        db.execute('ALTER TABLE observations ADD COLUMN version TEXT')


def last_sequence(db: sqlite3.Connection, session: str) -> int:
    return db.execute('''
        SELECT COALESCE(MAX(sequence), 0) FROM observations WHERE session = ?
    ''', (session,)).fetchone()[0]


def append_observation(db: sqlite3.Connection, session: str, center: Cell,
                       request_id: str, axis: str, version: str | None = None) -> Observation:
    sequence = last_sequence(db, session) + 1
    db.execute('''
        INSERT INTO observations (session, sequence, x, y, request_id, axis, version)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (session, sequence, *center, request_id, axis, version))
    return Observation(sequence, center, request_id, axis, version)


def backfill_observation_versions(db: sqlite3.Connection, session: str, version: str) -> None:
    db.execute('''
        UPDATE observations SET version = ? WHERE session = ? AND version IS NULL
    ''', (version, session))


def read_observations_through(db: sqlite3.Connection, session: str,
                              sequence: int) -> tuple[Observation, ...]:
    rows = db.execute('''
        SELECT sequence, x, y, request_id, axis, version FROM observations
        WHERE session = ? AND sequence <= ? ORDER BY sequence
    ''', (session, sequence))
    return tuple(Observation(row['sequence'], (row['x'], row['y']), row['request_id'], row['axis'],
                             row['version'])
                 for row in rows)
