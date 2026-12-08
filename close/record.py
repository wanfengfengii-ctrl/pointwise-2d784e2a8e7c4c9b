import json
import sqlite3
from dataclasses import dataclass

from close.coverage import build_coverage
from close.cut import prepare_cut
from slide.grid import BusinessError, Cell, identifier
from viewer.lens import read_lens_order
from viewer.observations import Observation, read_observations_through


@dataclass(frozen=True, slots=True)
class ObservationRecord:
    receipt_id: str
    session: str
    through_sequence: int
    walk: tuple[Observation, ...]
    coverage: tuple[Cell, ...]
    lens_change: dict | None = None

    def payload(self) -> dict:
        result = {
            'receipt_id': self.receipt_id,
            'session': self.session,
            'through_sequence': self.through_sequence,
            'walk': [observation.payload() for observation in self.walk],
            'coverage': [list(cell) for cell in self.coverage],
            'coverage_count': len(self.coverage),
        }
        if self.lens_change is not None:
            result['lens_change'] = self.lens_change
        return result


def init_observation_records(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS observation_records (
            receipt_id TEXT PRIMARY KEY NOT NULL,
            session TEXT NOT NULL UNIQUE REFERENCES viewer_sessions(session),
            record TEXT NOT NULL
        )
    ''')


def read_signed_record(db: sqlite3.Connection, receipt_id: str) -> ObservationRecord | None:
    row = db.execute('SELECT record FROM observation_records WHERE receipt_id = ?', (receipt_id,)).fetchone()
    if row is None:
        return None
    data = json.loads(row['record'])
    walk = tuple(Observation(item['sequence'], tuple(item['center']), item['request_id'], item['axis'],
                             item.get('version'))
                 for item in data['walk'])
    coverage = tuple(tuple(cell) for cell in data['coverage'])
    return ObservationRecord(receipt_id, data['session'], data['through_sequence'], walk, coverage,
                             data.get('lens_change'))


def close_run(db: sqlite3.Connection, session: str, receipt_id: str) -> dict:
    identifier(session, 'session')
    identifier(receipt_id, 'receipt_id')
    with db:
        db.execute('BEGIN IMMEDIATE')
        existing = read_signed_record(db, receipt_id)
        if existing is not None:
            if existing.session != session:
                raise BusinessError('record_conflict', 'The record number binds a different lesson')
            return {'status': 'signed', 'record': existing.payload()}
        cut = prepare_cut(db, session)
        if cut is None:
            return {'status': 'closing_pending', 'session': session}
        walk = read_observations_through(db, cut.session, cut.through_sequence)
        lens_order = read_lens_order(db, cut.session)
        lens_change = lens_order.receipt if lens_order is not None else None
        record = ObservationRecord(receipt_id, cut.session, cut.through_sequence, walk,
                                   build_coverage(walk), lens_change)
        payload = record.payload()
        db.execute('INSERT INTO observation_records (receipt_id, session, record) VALUES (?, ?, ?)',
                   (receipt_id, session, json.dumps(payload, ensure_ascii=False, separators=(',', ':'))))
        return {'status': 'signed', 'record': payload}
