from copy import deepcopy
from datetime import datetime

import pytest

from quietinstall.fitting_options.contracts import Principal
from quietinstall.install_brief.contracts import InputProblem


CLOCK = datetime.fromisoformat('2030-06-05T14:00:00+00:00')


@pytest.fixture
def operator():
    return Principal('preview-operator', frozenset(('crew-desk',)), True)


def assignment(plan, job_id):
    rows = [item for item in plan['assignments'] if item['job_id'] == job_id]
    assert len(rows) == 1
    return rows[0]


def test_roster_assigns_every_job_and_keeps_specialist_for_rush_work(night_desk, roster_payload, operator):
    plan = night_desk.roster(deepcopy(roster_payload), operator, clock=CLOCK)
    assert plan['action'] == 'publish-duty-roster'
    assert plan['evidence']['jobs_total'] == 4
    assert plan['evidence']['assigned'] == 4
    assert plan['manual_review'] == []

    rush = assignment(plan, 'job-rush-rockwool')
    assert rush['crew_id'] == 'crew-002'
    assert 'special-panel-specialist' in rush['reason']

    # The special-panel veteran must not be consumed by ordinary felt work.
    ordinary_crews = {
        assignment(plan, job_id)['crew_id']
        for job_id in ('job-standard-a', 'job-standard-b', 'job-rush-felt')
    }
    assert 'crew-002' not in ordinary_crews
    assert 'crew-005' not in ordinary_crews

    # Overlapping ordinary jobs cannot share a crew.
    standard = {job_id: assignment(plan, job_id)['crew_id']
                for job_id in ('job-standard-a', 'job-standard-b')}
    assert standard['job-standard-a'] != standard['job-standard-b']
    assert set(plan['recall_channels']) == {'material-skills', 'job-history', 'travel-distance'}
    assert all(count >= 1 for count in plan['recall_channels'].values())


def test_roster_replays_identical_queue_and_allows_replan_before_signoff(night_desk, roster_payload, operator):
    first = night_desk.roster(deepcopy(roster_payload), operator, clock=CLOCK)
    second = night_desk.roster(deepcopy(roster_payload), operator, clock=CLOCK)
    assert second['assignments'] == first['assignments']
    assert second['stored'] is False

    # Before any signoff, a changed job is a legitimate recompute of the queue.
    changed = deepcopy(roster_payload)
    changed['jobs'][0]['facts']['panel_mm'] = 1175
    replanned = night_desk.roster(changed, operator, clock=CLOCK)
    assert replanned['stored'] is False
    assert replanned['evidence']['jobs_total'] == 4


def test_changing_a_signed_off_job_is_rejected_on_replan(night_desk, roster_payload, operator):
    scope = roster_payload['estate']
    roster_id = roster_payload['roster_id']
    baseline = night_desk.roster(deepcopy(roster_payload), operator, clock=CLOCK)
    first_crew = assignment(baseline, 'job-standard-a')['crew_id']
    night_desk.roster_signoff(
        roster_id, scope,
        {'job_id': 'job-standard-a', 'choice': first_crew},
        operator, clock=CLOCK,
    )
    tampered = deepcopy(roster_payload)
    target = next(job for job in tampered['jobs'] if job['id'] == 'job-standard-a')
    target['facts']['panel_mm'] = 1175
    from quietinstall.crew_releases.contracts import ShiftConflict
    with pytest.raises(ShiftConflict, match='locked_job_input_changed'):
        night_desk.roster(tampered, operator, clock=CLOCK)


def test_signed_off_assignment_keeps_crew_and_window_when_new_job_arrives(night_desk, roster_payload, operator):
    scope = roster_payload['estate']
    roster_id = roster_payload['roster_id']
    baseline = night_desk.roster(deepcopy(roster_payload), operator, clock=CLOCK)
    first_crew = assignment(baseline, 'job-standard-a')['crew_id']

    signed = night_desk.roster_signoff(
        roster_id, scope,
        {'job_id': 'job-standard-a', 'choice': first_crew},
        operator, clock=CLOCK,
    )
    assert signed['changed'] is True
    # Re-signing the same job replays the first acceptance instead of overwriting it.
    again = night_desk.roster_signoff(
        roster_id, scope,
        {'job_id': 'job-standard-a', 'choice': first_crew},
        operator, clock=CLOCK,
    )
    assert again['changed'] is False
    assert again['first_checked_at'] == signed['first_checked_at']

    # A new overlapping job enters the queue and the roster is recomputed.
    enlarged = deepcopy(roster_payload)
    enlarged['jobs'].append({
        'id': 'job-just-in',
        'label': '新入队普通单',
        'urgency': 'normal',
        'panel_kind': 'standard',
        'facts': {
            'material': 'felt', 'panel_mm': 1120, 'lift_clearance_mm': 1400,
            'start_at': '2030-06-05T14:45:00Z', 'finish_at': '2030-06-05T16:10:00Z',
            'noise_authorized': True, 'easting': 4.1, 'northing': 1.1, 'max_drive': 6,
        },
    })
    replanned = night_desk.roster(enlarged, operator, clock=CLOCK)
    kept = assignment(replanned, 'job-standard-a')
    assert kept['crew_id'] == first_crew
    assert kept['locked'] is True
    assert replanned['locked_jobs'] == ['job-standard-a']

    # The newcomer cannot take the locked crew during the overlapping window.
    newcomer = assignment(replanned, 'job-just-in')
    assert newcomer['crew_id'] != first_crew


def test_signoff_rejects_a_choice_that_is_not_on_the_roster(night_desk, roster_payload, operator):
    night_desk.roster(deepcopy(roster_payload), operator, clock=CLOCK)
    with pytest.raises(InputProblem, match='not_on_roster_assignment'):
        night_desk.roster_signoff(
            roster_payload['roster_id'], roster_payload['estate'],
            {'job_id': 'job-standard-a', 'choice': 'crew-005'},
            operator, clock=CLOCK,
        )


def test_job_with_no_qualified_crew_is_held_for_manual_desk_while_others_continue(night_desk, roster_payload, operator):
    payload = deepcopy(roster_payload)
    # No catalog crew supports this material, so the job cannot be staffed.
    payload['roster_id'] = 'orchard-night-manual-case'
    payload['jobs'] = [
        {
            'id': 'job-unknown-material',
            'label': '无人可接的特殊材质单',
            'urgency': 'urgent',
            'panel_kind': 'special',
            'facts': {
                'material': 'unobtainium', 'panel_mm': 1200, 'lift_clearance_mm': 1500,
                'start_at': '2030-06-05T15:00:00Z', 'finish_at': '2030-06-05T16:30:00Z',
                'noise_authorized': True, 'easting': 4.8, 'northing': 1.6, 'max_drive': 6,
            },
        },
        payload['jobs'][0],
    ]
    plan = night_desk.roster(payload, operator, clock=CLOCK)
    held = {item['job_id']: item for item in plan['manual_review']}
    assert set(held) == {'job-unknown-material'}
    assert held['job-unknown-material']['reason'] == 'no_admissible_crew'
    assert assignment(plan, 'job-standard-a')['crew_id']


def test_roster_receipt_replays_the_stored_plan(night_desk, roster_payload, operator):
    stored = night_desk.roster(deepcopy(roster_payload), operator, clock=CLOCK)
    receipt = night_desk.roster_receipt(
        roster_payload['roster_id'], roster_payload['estate'], operator, clock=CLOCK)
    assert receipt['assignments'] == stored['assignments']
    assert receipt['roster_id'] == stored['roster_id']


def test_roster_requires_operator_principal(night_desk, roster_payload):
    reader = Principal('public', frozenset(), False)
    with pytest.raises(InputProblem, match='operator_required'):
        night_desk.roster(deepcopy(roster_payload), reader, clock=CLOCK)
