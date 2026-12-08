import sqlite3

from slide.grid import BusinessError, HttpReply, axis_index, identifier
from viewer.lens import (
    build_frame,
    order_payload,
    plan_exists_from,
    read_lens_order,
    switch_now_feasible,
    _save_switch,
)
from viewer.motion import finish_track, read_active_tracks
from viewer.observations import append_observation
from viewer.sessions import require_session, set_center, view_payload
from slide.versions import read_version


def step(db: sqlite3.Connection, session: str, axis: str) -> dict | HttpReply:
    identifier(session, 'session')
    moving = axis_index(axis)
    with db:
        db.execute('BEGIN IMMEDIATE')
        loaded = require_session(db, session)
        if loaded.stopped:
            raise BusinessError('session_stopped', 'The lesson has already stopped')
        track = read_active_tracks(db, session).get(axis)
        if track is None:
            return {'status': 'idle', 'center': list(loaded.center)}

        order = read_lens_order(db, session)
        coordinates = list(loaded.center)
        coordinates[moving] += 1 if track.target > coordinates[moving] else -1
        center = (coordinates[0], coordinates[1])

        if order is not None:
            # The live displayed version is the session version (updated when
            # the lens actually switches); before switching it is the opening one.
            current_version = read_version(db, loaded.slide_id, loaded.version)
            if current_version is None or not current_version.mask.contains(center):
                # The trial cell is blank in the version currently on display:
                # refuse the trial, keep the lens center and walk sequence.
                return HttpReply(202, order_payload(db, order))

            if order.status == 'waiting':
                from_slide = read_version(db, loaded.slide_id, order.from_version)
                to_slide = read_version(db, loaded.slide_id, order.to_version)
                if from_slide is None or to_slide is None:
                    raise BusinessError('not_found', 'A lens version does not exist for this slide')
                tracks_after = read_active_tracks(db, session)
                if center[moving] == track.target:
                    tracks_after.pop(axis, None)
                # A pre-confirmation step is only allowed when the resulting
                # state still contains a reachable qualified switch position.
                if not plan_exists_from(center, tracks_after,
                                         from_slide.mask, to_slide.mask):
                    return HttpReply(202, order_payload(db, order))

        set_center(db, session, center)
        if order is None:
            observation = append_observation(db, session, center, track.request_id, axis)
        else:
            displayed_version = (order.to_version if order.status == 'switched'
                                else order.from_version)
            observation = append_observation(db, session, center, track.request_id, axis,
                                            displayed_version)
        if center[moving] == track.target:
            finish_track(db, session, axis)

        # Auto policy: the first qualified position reached by the actual walk
        # switches immediately. The arriving step was already recorded under the
        # pre-switch displayed version.
        if order is not None and order.status == 'waiting' and order.policy == 'auto':
            to_slide = read_version(db, loaded.slide_id, order.to_version)
            tracks_now = read_active_tracks(db, session)
            if to_slide is not None and switch_now_feasible(center, tracks_now, to_slide.mask):
                _save_switch(db, order, center, observation.sequence)

        return {'status': 'stepped', 'observation': observation.payload()}


def view(db: sqlite3.Connection, session: str) -> dict:
    identifier(session, 'session')
    with db:
        db.execute('BEGIN')
        loaded = require_session(db, session)
        active = [track.payload() for track in read_active_tracks(db, session).values()]
        return view_payload(loaded, active)
