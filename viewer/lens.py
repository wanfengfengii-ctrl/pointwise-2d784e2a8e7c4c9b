"""在途换倍率（lens change）口径与换镜单状态机。

公布口径（全服务默认 ``auto``）：

* 受理只看一件事——从申请时的镜心与尚未走完的原移镜轨出发，是否存在一个
  合格换镜点：换镜点镜心在目标版可观察；换镜前的前缀步在开场版可观察；
  换镜后至少还剩一个实际走格，且后缀的任意交错走法能全部落在目标版遮罩内。
* ``auto``：在实际走格途中遇到的第一个合格位置（含申请当时的镜心）立即换镜；
  跨到某格后立即换镜时，到达该格的步仍记换镜前实显版。
* ``confirm``：由讲解员在合格位置调用 ``/lens-confirm``；确认前的每一步都必须
  保留至少一个后续合格换镜点，否则该试走返回 202 且不落格、不增序号。

两种策略共用同一套可行性判定，只有换镜触发时机不同。
"""

import json
import sqlite3
from dataclasses import dataclass

from slide.grid import BusinessError, Cell, HttpReply, axis_index, identifier
from slide.versions import read_version
from viewer.observations import backfill_observation_versions, last_sequence
from viewer.sessions import read_session

POLICIES = ('auto', 'confirm')
DEFAULT_POLICY = 'auto'


@dataclass(frozen=True, slots=True)
class LensOrder:
    session: str
    request_id: str
    from_version: str
    to_version: str
    policy: str
    status: str  # waiting | switched
    center: Cell | None
    after_sequence: int | None
    receipt: dict | None
    batch_requests: tuple[str, ...]


def init_lens_changes(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS lens_changes (
            session TEXT PRIMARY KEY NOT NULL REFERENCES viewer_sessions(session),
            request_id TEXT NOT NULL,
            from_version TEXT NOT NULL,
            to_version TEXT NOT NULL,
            policy TEXT NOT NULL CHECK (policy IN ('auto', 'confirm')),
            status TEXT NOT NULL CHECK (status IN ('waiting', 'switched')),
            center_x INTEGER,
            center_y INTEGER,
            after_sequence INTEGER,
            receipt TEXT,
            batch_requests TEXT NOT NULL DEFAULT '[]',
            UNIQUE (session, request_id)
        )
    ''')


def _row_to_order(row: sqlite3.Row) -> LensOrder:
    receipt = json.loads(row['receipt']) if row['receipt'] else None
    center = None
    if row['center_x'] is not None and row['center_y'] is not None:
        center = (row['center_x'], row['center_y'])
    return LensOrder(
        session=row['session'], request_id=row['request_id'],
        from_version=row['from_version'], to_version=row['to_version'],
        policy=row['policy'], status=row['status'], center=center,
        after_sequence=row['after_sequence'], receipt=receipt,
        batch_requests=tuple(json.loads(row['batch_requests'] or '[]')),
    )


def read_lens_order(db: sqlite3.Connection, session: str) -> LensOrder | None:
    row = db.execute('SELECT * FROM lens_changes WHERE session = ?', (session,)).fetchone()
    return _row_to_order(row) if row is not None else None


def read_lens_order_for_request(db: sqlite3.Connection, session: str,
                                request_id: str) -> LensOrder | None:
    order = read_lens_order(db, session)
    if order is None or order.request_id != request_id:
        return None
    return order


# ---------------------------------------------------------------------------
# Feasibility engine: the remaining unit steps form a monotone two-axis DAG.
# Node (i, j) is the center after i x-steps and j y-steps; every edge lands on
# the destination node's cell.
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class StepFrame:
    center: Cell
    sx: int  # x direction sign, 0 when no x steps remain
    sy: int
    nx: int
    ny: int

    def node(self, i: int, j: int) -> Cell:
        return (self.center[0] + self.sx * i, self.center[1] + self.sy * j)


def build_frame(center: Cell, tracks: dict) -> StepFrame:
    sx = nx = sy = ny = 0
    x_track = tracks.get('x')
    y_track = tracks.get('y')
    if x_track is not None:
        remaining = x_track.target - center[0]
        if remaining != 0:
            sx = 1 if remaining > 0 else -1
            nx = abs(remaining)
    if y_track is not None:
        remaining = y_track.target - center[1]
        if remaining != 0:
            sy = 1 if remaining > 0 else -1
            ny = abs(remaining)
    return StepFrame(center, sx, sy, nx, ny)


def _prefix_reachability(frame: StepFrame, mask) -> list[list[bool]]:
    """Nodes reachable from (0,0) when every landed edge cell is in mask."""
    reach = [[False] * (frame.ny + 1) for _ in range(frame.nx + 1)]
    reach[0][0] = True
    for i in range(frame.nx + 1):
        for j in range(frame.ny + 1):
            if not reach[i][j]:
                continue
            if i < frame.nx and mask.contains(frame.node(i + 1, j)):
                reach[i + 1][j] = True
            if j < frame.ny and mask.contains(frame.node(i, j + 1)):
                reach[i][j + 1] = True
    return reach


def _suffix_table(frame: StepFrame, mask) -> list[list[bool]]:
    """Whether node (i,j) can reach the end with every landed cell in mask."""
    ok = [[False] * (frame.ny + 1) for _ in range(frame.nx + 1)]
    ok[frame.nx][frame.ny] = True
    for i in range(frame.nx, -1, -1):
        for j in range(frame.ny, -1, -1):
            if i == frame.nx and j == frame.ny:
                continue
            if i < frame.nx and mask.contains(frame.node(i + 1, j)) and ok[i + 1][j]:
                ok[i][j] = True
            if j < frame.ny and mask.contains(frame.node(i, j + 1)) and ok[i][j + 1]:
                ok[i][j] = True
    return ok


def valid_switch_splits(frame: StepFrame, from_mask, to_mask):
    """Yield split nodes (i, j) that are qualified switch positions.

    A split consumes (i, j) prefix steps under the opening version; the switch
    happens at node cell under the target version; at least one step must stay
    for the target version suffix.
    """
    prefix = _prefix_reachability(frame, from_mask)
    suffix = _suffix_table(frame, to_mask)
    for i in range(frame.nx + 1):
        for j in range(frame.ny + 1):
            remaining = (frame.nx - i) + (frame.ny - j)
            if remaining < 1:
                continue
            if not prefix[i][j]:
                continue
            if not to_mask.contains(frame.node(i, j)):
                continue
            if suffix[i][j]:
                yield i, j


def switch_now_feasible(center: Cell, tracks: dict, to_mask) -> bool:
    """Whether switching at the current center can honour the whole batch."""
    frame = build_frame(center, tracks)
    if frame.nx + frame.ny < 1:
        return False
    if not to_mask.contains(center):
        return False
    return _suffix_table(frame, to_mask)[0][0]


def plan_exists_from(center: Cell, tracks: dict, from_mask, to_mask) -> bool:
    frame = build_frame(center, tracks)
    return any(valid_switch_splits(frame, from_mask, to_mask))


def lens_batch_unfinished(db: sqlite3.Connection, order: LensOrder) -> bool:
    """The original batch of started tracks must finish before new starts."""
    if not order.batch_requests:
        return False
    placeholders = ','.join('?' for _ in order.batch_requests)
    row = db.execute(f'''
        SELECT COUNT(*) AS n FROM active_tracks
        WHERE session = ? AND request_id IN ({placeholders})
    ''', (order.session, *order.batch_requests)).fetchone()
    return row['n'] > 0


# ---------------------------------------------------------------------------
# Order payload and persistence
# ---------------------------------------------------------------------------

def order_payload(db: sqlite3.Connection, order: LensOrder) -> dict:
    can_switch = False
    if order.status == 'waiting':
        loaded = read_session(db, order.session)
        if loaded is not None and not loaded.stopped:
            # Local import keeps the dependency graph acyclic.
            from viewer.motion import read_active_tracks
            to_version = read_version(db, loaded.slide_id, order.to_version)
            if to_version is not None:
                tracks = read_active_tracks(db, order.session)
                can_switch = switch_now_feasible(loaded.center, tracks, to_version.mask)
    return {
        'session': order.session,
        'request_id': order.request_id,
        'from_version': order.from_version,
        'to_version': order.to_version,
        'policy': order.policy,
        'status': order.status,
        'can_switch': bool(can_switch),
        'receipt': order.receipt,
    }


def _save_switch(db: sqlite3.Connection, order: LensOrder, center: Cell,
                 after_sequence: int) -> dict:
    receipt = {
        'session': order.session,
        'request_id': order.request_id,
        'from_version': order.from_version,
        'to_version': order.to_version,
        'center': list(center),
        'after_sequence': after_sequence,
    }
    db.execute('''
        UPDATE lens_changes
        SET status = 'switched', center_x = ?, center_y = ?,
            after_sequence = ?, receipt = ?
        WHERE session = ?
    ''', (center[0], center[1], after_sequence,
          json.dumps(receipt, ensure_ascii=False, separators=(',', ':')), order.session))
    # The pinned manifest stays on the opening version; the live display version
    # follows the actual lens state, and new starts are judged against it.
    db.execute('UPDATE viewer_sessions SET version = ? WHERE session = ?',
               (order.to_version, order.session))
    return receipt


def _load_masks(db: sqlite3.Connection, loaded, order: LensOrder):
    from_slide = read_version(db, loaded.slide_id, order.from_version)
    to_slide = read_version(db, loaded.slide_id, order.to_version)
    if from_slide is None or to_slide is None:
        raise BusinessError('not_found', 'A lens version does not exist for this slide')
    return from_slide, to_slide


# ---------------------------------------------------------------------------
# HTTP operations
# ---------------------------------------------------------------------------

def apply_lens_change(db: sqlite3.Connection, session: str, request_id: str,
                      version: str, policy: str = DEFAULT_POLICY) -> dict:
    identifier(session, 'session')
    identifier(request_id, 'request_id')
    identifier(version, 'version')
    if policy not in POLICIES:
        raise ValueError('policy must be auto or confirm')
    with db:
        db.execute('BEGIN IMMEDIATE')
        from viewer.sessions import require_session
        loaded = require_session(db, session)

        existing = read_lens_order(db, session)
        if existing is not None:
            if existing.request_id != request_id:
                raise BusinessError('lens_conflict',
                                    'This session already has a lens-change order under another request number')
            if existing.to_version != version:
                raise BusinessError('lens_conflict',
                                    'The accepted lens-change request binds different parameters')
            # Same original number and parameters: reclaim the fixed order.
            return order_payload(db, existing)

        if loaded.stopped:
            raise BusinessError('session_stopped', 'The lesson has already stopped')

        from_slide = read_version(db, loaded.slide_id, loaded.version)
        if from_slide is None:
            raise BusinessError('not_found', 'The opening slide version does not exist')
        to_slide = read_version(db, loaded.slide_id, version)
        if to_slide is None:
            raise BusinessError('not_found', 'Target slide version does not exist')
        if version == loaded.version:
            raise BusinessError('lens_conflict', 'The close-up version must differ from the shown version')
        if to_slide.bounds != from_slide.bounds:
            raise BusinessError('lens_conflict', 'The close-up version must use the same grid bounds')

        from viewer.motion import read_active_tracks
        tracks = read_active_tracks(db, session)
        frame = build_frame(loaded.center, tracks)
        splits = list(valid_switch_splits(frame, from_slide.mask, to_slide.mask))
        if not splits:
            # No admissible switch plan: reject without binding anything; the
            # original walk and its receipts continue unchanged.
            raise BusinessError('lens_conflict',
                                'No lens-change position can complete the original moves')

        batch_requests = tuple(track.request_id for track in tracks.values())
        db.execute('''
            INSERT INTO lens_changes
            (session, request_id, from_version, to_version, policy, status,
             batch_requests)
            VALUES (?, ?, ?, ?, ?, 'waiting', ?)
        ''', (session, request_id, loaded.version, version, policy,
              json.dumps(batch_requests, separators=(',', ':'))))
        order = read_lens_order(db, session)
        # Every step already walked before the application was shown in the
        # opening version.
        backfill_observation_versions(db, session, loaded.version)

        if policy == 'auto' and switch_now_feasible(loaded.center, tracks, to_slide.mask):
            receipt = _save_switch(db, order, loaded.center, last_sequence(db, session))
            order = read_lens_order(db, session)
            return order_payload(db, order) if order is not None else {
                'session': session, 'request_id': request_id,
                'from_version': loaded.version, 'to_version': version,
                'policy': policy, 'status': 'switched', 'can_switch': False,
                'receipt': receipt,
            }
        return order_payload(db, order)

    # The `with db` block commits/rollbacks; the return inside it is fine.


def get_lens_change(db: sqlite3.Connection, session: str, request_id: str) -> dict:
    identifier(session, 'session')
    identifier(request_id, 'request_id')
    with db:
        db.execute('BEGIN')
        order = read_lens_order_for_request(db, session, request_id)
        if order is None:
            raise BusinessError('not_found', 'Lens-change order does not exist')
        return order_payload(db, order)


def confirm_lens_change(db: sqlite3.Connection, session: str, request_id: str) -> dict | HttpReply:
    identifier(session, 'session')
    identifier(request_id, 'request_id')
    with db:
        db.execute('BEGIN IMMEDIATE')
        order = read_lens_order_for_request(db, session, request_id)
        if order is None:
            raise BusinessError('not_found', 'Lens-change order does not exist')
        if order.status == 'switched':
            # Re-claim of the fixed original receipt after a lost reply/restart.
            return order_payload(db, order)

        from viewer.sessions import require_session
        loaded = require_session(db, session)
        if loaded.stopped:
            raise BusinessError('session_stopped', 'The lesson has already stopped')
        from_slide, to_slide = _load_masks(db, loaded, order)
        from viewer.motion import read_active_tracks
        tracks = read_active_tracks(db, session)
        if not switch_now_feasible(loaded.center, tracks, to_slide.mask):
            return HttpReply(202, order_payload(db, order))
        after_sequence = last_sequence(db, session)
        _save_switch(db, order, loaded.center, after_sequence)
        refreshed = read_lens_order(db, session)
        return order_payload(db, refreshed)
