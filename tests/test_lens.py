import unittest

from tests.support import Lab, HttpCase, observation, sample, scenario


LENS_SESSION = 'lens-example'


def register_lens_slides(lab: Lab, *, detail_observable=None, detail_version='detail',
                         detail_bounds=None):
    fixture = sample('lens')
    for slide in fixture['slides']:
        if slide['version'] == 'detail' and detail_observable is not None:
            slide = {**slide, 'version': detail_version, 'observable': detail_observable}
            if detail_bounds is not None:
                slide['bounds'] = detail_bounds
        lab.post('/slides', **slide)
    return fixture


def load_lens(lab: Lab, session=LENS_SESSION, *, version='wide', route=None, origin=None):
    fixture = sample('lens')
    lesson = {**fixture['lesson'], 'session': session, 'version': version}
    if route is not None:
        lesson['route'] = route
    if origin is not None:
        lesson['origin'] = origin
    frozen = lab.post('/lessons', **lesson)
    loaded = lab.post('/load', manifest=frozen['manifest'])
    return frozen['manifest'], loaded


def start_lens_moves(lab: Lab, session=LENS_SESSION, move_ids=('X', 'Y')):
    fixture = sample('lens')
    by_id = {move['request_id']: move for move in fixture['moves']}
    starts = []
    for request_id in move_ids:
        move = {**by_id[request_id], 'session': session}
        starts.append(lab.post('/moves', **move))
    return starts


def versioned(seq, x, y, request_id, axis, version):
    return {**observation(seq, x, y, request_id, axis), 'version': version}


class AutoPolicyTests(HttpCase):
    """The published service default is the auto 口径."""

    def test_canonical_auto_flow(self):
        lab = self.lab
        register_lens_slides(lab)
        _, loaded = load_lens(lab)
        self.assertEqual((loaded['version'], loaded['center']), ('wide', [0, 0]))
        starts = start_lens_moves(lab)
        self.assertEqual([s['status'] for s in starts], ['started', 'started'])

        order = lab.lens_change()
        self.assertEqual(order, {
            'session': LENS_SESSION, 'request_id': 'L',
            'from_version': 'wide', 'to_version': 'detail',
            'policy': 'auto', 'status': 'switched', 'can_switch': False,
            'receipt': {
                'session': LENS_SESSION, 'request_id': 'L',
                'from_version': 'wide', 'to_version': 'detail',
                'center': [0, 0], 'after_sequence': 0,
            },
        })
        self.assertEqual(lab.view(LENS_SESSION)['version'], 'detail')

        # The Y-first trial enters [0,1], blank in detail: 202, no move,
        # no sequence consumed.
        blocked = lab.call('POST', '/step',
                           payload={'session': LENS_SESSION, 'axis': 'y'}, expect=202)
        self.assertEqual(blocked['status'], 'switched')
        self.assertEqual(blocked['receipt']['after_sequence'], 0)
        self.assertEqual(lab.view(LENS_SESSION)['center'], [0, 0])

        walk = [lab.step('x', session=LENS_SESSION)['observation'],
                lab.step('y', session=LENS_SESSION)['observation'],
                lab.step('x', session=LENS_SESSION)['observation']]
        expected = [versioned(1, 1, 0, 'X', 'x', 'detail'),
                    versioned(2, 1, 1, 'Y', 'y', 'detail'),
                    versioned(3, 2, 1, 'X', 'x', 'detail')]
        self.assertEqual(walk, expected)
        self.assertEqual(lab.view(LENS_SESSION)['center'], [2, 1])

        # Query is read-only and same-number re-POST reclaims the fixed receipt.
        self.assertEqual(lab.lens_status(), order)
        self.assertEqual(lab.lens_change(), order)
        self.assertEqual(lab.lens_confirm(), order)
        self.assertEqual(lab.status('X', session=LENS_SESSION), starts[0])

        signed = lab.close('lens-auto', session=LENS_SESSION)['record']
        self.assertEqual(signed, {
            'receipt_id': 'lens-auto', 'session': LENS_SESSION, 'through_sequence': 3,
            'walk': expected,
            'coverage': [[1, 0], [1, 1], [2, 1]], 'coverage_count': 3,
            'lens_change': order['receipt'],
        })

        lab.restart()
        self.assertEqual(lab.get('/records', receipt_id='lens-auto')['record'], signed)
        self.assertEqual(lab.lens_status(), order)
        self.assertEqual(lab.lens_change(), order)
        scenario('L1-auto', {'policy': 'auto', 'session': LENS_SESSION, 'apply_center': [0, 0],
                             'first_trial_axis': 'y'},
                 {'status': 'switched', 'after_sequence': 0,
                  'walk_versions': ['detail', 'detail', 'detail'],
                  'coverage': [[1, 0], [1, 1], [2, 1]]},
                 {'status': order['status'], 'after_sequence': order['receipt']['after_sequence'],
                  'walk_versions': [w['version'] for w in signed['walk']],
                  'coverage': signed['coverage']},
                 {'lens_change': order['receipt']}, {'lens_change': signed['lens_change']},
                 ['viewer/lens.py', 'viewer/progress.py', 'viewer/observations.py',
                  'close/record.py', 'viewer/http_service.py'],
                 '自动口径在申请镜心 [0,0] 即首个合格位置换镜；纵轴先试走落入细看版空白 [0,1] 返回 202 不落格，横纵横三笔均按 detail 实显，after_sequence=0。')

    def test_deferred_auto_switch_at_first_qualified_cell(self):
        lab = self.lab
        register_lens_slides(lab)
        load_lens(lab)
        start_lens_moves(lab)
        # Walk Y into [0,1] under wide before applying; that cell is blank in
        # detail, so the order waits for the next qualified position [1,1].
        first = lab.step('y', session=LENS_SESSION)['observation']
        self.assertEqual(first, observation(1, 0, 1, 'Y', 'y'))

        order = lab.lens_change()
        self.assertEqual(order['status'], 'waiting')
        self.assertEqual(order['can_switch'], False)
        self.assertIsNone(order['receipt'])
        self.assertEqual(lab.view(LENS_SESSION)['version'], 'wide')

        arriving = lab.step('x', session=LENS_SESSION)['observation']
        # The step that reaches the switch cell is still displayed wide.
        self.assertEqual(arriving, versioned(2, 1, 1, 'X', 'x', 'wide'))
        switched = lab.lens_status()
        self.assertEqual(switched['status'], 'switched')
        self.assertEqual(switched['receipt']['center'], [1, 1])
        self.assertEqual(switched['receipt']['after_sequence'], 2)
        self.assertEqual(lab.view(LENS_SESSION)['version'], 'detail')

        last = lab.step('x', session=LENS_SESSION)['observation']
        self.assertEqual(last, versioned(3, 2, 1, 'X', 'x', 'detail'))

        record = lab.close('lens-deferred', session=LENS_SESSION)['record']
        self.assertEqual([item['version'] for item in record['walk']],
                         ['wide', 'wide', 'detail'])
        self.assertEqual(record['lens_change'], switched['receipt'])
        self.assertEqual(record['coverage'], [[0, 1], [1, 1], [2, 1]])

    def test_new_starts_wait_for_batch_and_then_use_detail(self):
        lab = self.lab
        full = [[x, y] for x in range(3) for y in range(2)]
        register_lens_slides(lab, detail_observable=full)
        load_lens(lab, session='gate')
        x_start = lab.move('X', 'x', 2, session='gate')
        self.assertEqual(x_start['status'], 'started')

        order = lab.lens_change(session='gate')
        self.assertEqual(order['status'], 'switched')
        self.assertEqual(order['receipt']['after_sequence'], 0)

        # Axis y is free and the detail mask is full; without the lens batch
        # gate this start would begin immediately.
        waiting = lab.move('Z', 'y', 1, session='gate')
        self.assertEqual(waiting, {'status': 'waiting'})
        self.assertEqual(lab.status('Z', session='gate'), {'status': 'waiting'})
        self.assertEqual(lab.move('Z', 'y', 1, session='gate'), {'status': 'waiting'})
        # The original batch receipt stays claimable.
        self.assertEqual(lab.status('X', session='gate'), x_start)

        self.assertEqual(lab.step('x', session='gate')['observation'],
                         versioned(1, 1, 0, 'X', 'x', 'detail'))
        self.assertEqual(lab.step('x', session='gate')['observation'],
                         versioned(2, 2, 0, 'X', 'x', 'detail'))

        z_start = lab.move('Z', 'y', 1, session='gate')
        self.assertEqual(z_start['status'], 'started')
        self.assertEqual(z_start['receipt']['center'], [2, 0])
        self.assertEqual(z_start['receipt']['start_sequence'], 2)
        z_step = lab.step('y', session='gate')['observation']
        self.assertEqual(z_step, versioned(3, 2, 1, 'Z', 'y', 'detail'))

        record = lab.close('gate-record', session='gate')['record']
        self.assertEqual(record['through_sequence'], 3)
        self.assertEqual([w['request_id'] for w in record['walk']], ['X', 'X', 'Z'])
        self.assertEqual(record['coverage'], [[1, 0], [2, 0], [2, 1]])
        self.assertEqual(record['lens_change']['request_id'], 'L')

    def test_application_conflicts_and_unknowns(self):
        lab = self.lab
        register_lens_slides(lab)
        load_lens(lab)
        start_lens_moves(lab)

        same_version = lab.lens_change(version='wide', expect=409)
        self.assertEqual(same_version['error'], 'lens_conflict')
        unknown_target = lab.lens_change(version='ghost', expect=404)
        self.assertEqual(unknown_target['error'], 'not_found')

        zoom = {'slide_id': 'pond-lens', 'version': 'zoom',
                'bounds': {'min_x': 0, 'max_x': 3, 'min_y': 0, 'max_y': 1},
                'observable': [[0, 0], [1, 0], [2, 0], [3, 0],
                               [0, 1], [1, 1], [2, 1], [3, 1]]}
        self.assertEqual(lab.post('/slides', **zoom)['status'], 'registered')
        bounds_conflict = lab.lens_change(request_id='Lz', version='zoom', expect=409)
        self.assertEqual(bounds_conflict['error'], 'lens_conflict')

        unknown_session = lab.lens_change(session='absent', expect=404)
        self.assertEqual(unknown_session['error'], 'not_found')

        accepted = lab.lens_change()
        self.assertEqual(accepted['status'], 'switched')
        self.assertEqual(lab.lens_status(request_id='M', expect=404)['error'], 'not_found')
        self.assertEqual(lab.lens_confirm(request_id='M', expect=404)['error'], 'not_found')
        other_number = lab.lens_change(request_id='L2', version='detail', expect=409)
        self.assertEqual(other_number['error'], 'lens_conflict')
        changed_params = lab.lens_change(request_id='L', version='wide', expect=409)
        self.assertEqual(changed_params['error'], 'lens_conflict')
        # The original order is untouched by the failed contentions.
        self.assertEqual(lab.lens_status()['receipt'], accepted['receipt'])

    def test_no_feasible_plan_returns_409_and_original_walk_continues(self):
        lab = self.lab
        register_lens_slides(lab, detail_observable=[[0, 0]], detail_version='blank')
        load_lens(lab, session='dead')
        starts = start_lens_moves(lab, session='dead')
        self.assertEqual([s['status'] for s in starts], ['started', 'started'])

        rejected = lab.lens_change(request_id='L', version='blank', session='dead', expect=409)
        self.assertEqual(rejected['error'], 'lens_conflict')
        self.assertEqual(lab.lens_status(session='dead', expect=404)['error'], 'not_found')

        # Original method proceeds exactly as before; no version fields appear.
        self.assertEqual(lab.step('y', session='dead')['observation'],
                         observation(1, 0, 1, 'Y', 'y'))
        self.assertEqual(lab.step('x', session='dead')['observation'],
                         observation(2, 1, 1, 'X', 'x'))
        self.assertEqual(lab.step('x', session='dead')['observation'],
                         observation(3, 2, 1, 'X', 'x'))
        self.assertEqual(lab.status('X', session='dead'), starts[0])

        record = lab.close('dead-record', session='dead')['record']
        self.assertNotIn('lens_change', record)
        self.assertTrue(all('version' not in item for item in record['walk']))
        self.assertEqual(record['coverage'], [[0, 1], [1, 1], [2, 1]])


class ConfirmPolicyTests(unittest.TestCase):
    def setUp(self):
        self.lab = self.enterContext(Lab('confirm'))

    def test_canonical_confirm_flow_with_202_guards_and_recovery(self):
        lab = self.lab
        register_lens_slides(lab)
        load_lens(lab)
        start_lens_moves(lab)

        order = lab.lens_change()
        self.assertEqual(order, {
            'session': LENS_SESSION, 'request_id': 'L',
            'from_version': 'wide', 'to_version': 'detail',
            'policy': 'confirm', 'status': 'waiting', 'can_switch': True,
            'receipt': None,
        })
        # Queries do not advance the switch.
        self.assertEqual(lab.lens_status(), order)
        self.assertEqual(lab.view(LENS_SESSION)['version'], 'wide')

        lab.restart()
        self.assertEqual(lab.lens_status(), order)
        self.assertEqual(lab.lens_change(), order)

        first = lab.step('y', session=LENS_SESSION)['observation']
        self.assertEqual(first, versioned(1, 0, 1, 'Y', 'y', 'wide'))

        # At [0,1] the switch moment is blank in detail: confirm -> 202.
        waiting = lab.lens_confirm(expect=202)
        self.assertEqual(waiting['status'], 'waiting')
        self.assertEqual(waiting['can_switch'], False)
        self.assertIsNone(waiting['receipt'])
        self.assertEqual(lab.view(LENS_SESSION)['center'], [0, 1])
        self.assertEqual(lab.view(LENS_SESSION)['version'], 'wide')

        second = lab.step('x', session=LENS_SESSION)['observation']
        self.assertEqual(second, versioned(2, 1, 1, 'X', 'x', 'wide'))

        # Trying to walk the final X before confirming would consume the last
        # step: 202 and the sequence is not advanced.
        blocked = lab.call('POST', '/step',
                           payload={'session': LENS_SESSION, 'axis': 'x'}, expect=202)
        self.assertEqual(blocked['status'], 'waiting')
        self.assertEqual(blocked['can_switch'], True)
        self.assertEqual(lab.view(LENS_SESSION)['center'], [1, 1])

        confirmed = lab.lens_confirm()
        self.assertEqual(confirmed['status'], 'switched')
        self.assertEqual(confirmed['can_switch'], False)
        self.assertEqual(confirmed['receipt'], {
            'session': LENS_SESSION, 'request_id': 'L',
            'from_version': 'wide', 'to_version': 'detail',
            'center': [1, 1], 'after_sequence': 2,
        })
        self.assertEqual(lab.view(LENS_SESSION)['version'], 'detail')

        third = lab.step('x', session=LENS_SESSION)['observation']
        self.assertEqual(third, versioned(3, 2, 1, 'X', 'x', 'detail'))

        # Re-confirm and same-param re-POST return the same original receipt.
        self.assertEqual(lab.lens_confirm(), confirmed)
        self.assertEqual(lab.lens_change(), confirmed)

        record = lab.close('lens-confirm', session=LENS_SESSION)['record']
        expected_walk = [first, second, third]
        self.assertEqual(record, {
            'receipt_id': 'lens-confirm', 'session': LENS_SESSION, 'through_sequence': 3,
            'walk': expected_walk,
            'coverage': [[0, 1], [1, 1], [2, 1]], 'coverage_count': 3,
            'lens_change': confirmed['receipt'],
        })
        lab.restart()
        self.assertEqual(lab.get('/records', receipt_id='lens-confirm')['record'], record)
        self.assertEqual(lab.lens_status()['receipt'], confirmed['receipt'])
        scenario('L2-confirm', {'policy': 'confirm', 'walk_order': 'Y,X,(blocked X),confirm,X',
                                'confirm_points': [[0, 1], [1, 1]]},
                 {'confirm_202_at': [0, 1], 'step_202_before_last': True,
                  'switched_center': [1, 1], 'after_sequence': 2,
                  'walk_versions': ['wide', 'wide', 'detail'],
                  'coverage': [[0, 1], [1, 1], [2, 1]]},
                 {'confirm_202_can_switch': waiting['can_switch'],
                  'blocked_202_status': blocked['status'],
                  'switched_center': confirmed['receipt']['center'],
                  'after_sequence': confirmed['receipt']['after_sequence'],
                  'walk_versions': [w['version'] for w in record['walk']],
                  'coverage': record['coverage']},
                 {'lens_change': confirmed['receipt']}, {'lens_change': record['lens_change']},
                 ['viewer/lens.py', 'viewer/progress.py', 'desk/reconcile.py',
                  'close/record.py', 'tests/test_lens.py'],
                 '确认口径先在原版走到 [0,1]（细看版空白）确认得 202；走到 [1,1] 后试走最后一格被 202 拦下且序号不变，确认换镜 after_sequence=2，末步按 detail。')

    def test_confirm_at_start_then_full_detail_walk(self):
        lab = self.lab
        register_lens_slides(lab)
        load_lens(lab)
        start_lens_moves(lab)
        order = lab.lens_change()
        self.assertTrue(order['can_switch'])
        confirmed = lab.lens_confirm()
        self.assertEqual(confirmed['receipt']['after_sequence'], 0)
        # With the switch at [0,0], Y-first is the bad interleaving (blank
        # [0,1]); the service refuses that trial and the X-Y-X order completes.
        self.assertEqual(lab.call('POST', '/step',
                                  payload={'session': LENS_SESSION, 'axis': 'y'}, expect=202)['status'],
                         'switched')
        walk = [lab.step('x', session=LENS_SESSION)['observation'],
                lab.step('y', session=LENS_SESSION)['observation'],
                lab.step('x', session=LENS_SESSION)['observation']]
        self.assertEqual([item['version'] for item in walk], ['detail'] * 3)
        record = lab.close('confirm-start', session=LENS_SESSION)['record']
        self.assertEqual(record['coverage'], [[1, 0], [1, 1], [2, 1]])
        self.assertEqual(record['lens_change']['after_sequence'], 0)


class OrdinaryRecordStructureTests(HttpCase):
    def test_plain_session_records_keep_original_shape(self):
        lab = self.lab
        lab.prepare()
        self.assertEqual(lab.move('A', 'x', 2)['status'], 'started')
        lab.step('x')
        lab.step('x')
        record = lab.close('plain-book')['record']
        self.assertNotIn('lens_change', record)
        self.assertEqual(record['walk'], [observation(1, 1, 0, 'A', 'x'),
                                          observation(2, 2, 0, 'A', 'x')])
        self.assertEqual(record['coverage'], [[1, 0], [2, 0]])
        self.assertEqual(lab.get('/records', receipt_id='plain-book')['record'], record)


if __name__ == '__main__':
    unittest.main()
