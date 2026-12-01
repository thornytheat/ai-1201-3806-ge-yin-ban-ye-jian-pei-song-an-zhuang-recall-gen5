from datetime import datetime, timezone

import pytest

from quietinstall.duty_roster.intake import parse_roster
from quietinstall.install_brief.contracts import InputProblem


CLOCK = datetime(2030, 6, 5, 14, 0, tzinfo=timezone.utc)
SCOPE = 'orchard-court'

WINDOW = {
    'material': 'felt',
    'panel_mm': 1180,
    'lift_clearance_mm': 1450,
    'start_at': '2030-06-05T14:20:00Z',
    'finish_at': '2030-06-05T15:45:00Z',
    'noise_authorized': True,
}


def job(identity, **overrides):
    return dict({'id': identity, 'facts': dict(WINDOW)}, **overrides)


def roster(*jobs, roster_id='night-1'):
    return {'roster_id': roster_id, 'estate': SCOPE, 'jobs': list(jobs)}


def test_valid_roster_parses_jobs_with_tier_facts():
    _, moment, entries = parse_roster(
        roster(job('a'), job('b', urgency='urgent', panel_kind='special')), SCOPE, CLOCK)
    assert moment == CLOCK
    assert [item.identity for item, _ in entries] == ['a', 'b']
    rush = entries[1][0]
    assert rush.urgency == 'urgent'
    assert rush.panel_kind == 'special'
    assert rush.request.facts['material'] == 'felt'


def test_missing_roster_identifier_is_rejected():
    payload = roster(job('a'))
    del payload['roster_id']
    with pytest.raises(InputProblem, match='invalid_identifier'):
        parse_roster(payload, SCOPE, CLOCK)


def test_unknown_top_level_and_job_fields_are_rejected():
    payload = roster(job('a'))
    payload['unexpected'] = True
    with pytest.raises(InputProblem, match='unknown_roster_field'):
        parse_roster(payload, SCOPE, CLOCK)
    bad = roster({**job('a'), 'zone': 'north'})
    with pytest.raises(InputProblem, match='unknown_roster_job_field'):
        parse_roster(bad, SCOPE, CLOCK)


def test_unknown_urgency_and_panel_kind_are_rejected():
    with pytest.raises(InputProblem, match='unknown_urgency'):
        parse_roster(roster(job('a', urgency='asap')), SCOPE, CLOCK)
    with pytest.raises(InputProblem, match='unknown_panel_kind'):
        parse_roster(roster(job('a', panel_kind='exotic')), SCOPE, CLOCK)


def test_duplicate_job_identifiers_are_rejected():
    with pytest.raises(InputProblem, match='duplicate_job_in_roster'):
        parse_roster(roster(job('a'), job('a')), SCOPE, CLOCK)


def test_every_job_requires_a_construction_window():
    facts = {key: value for key, value in WINDOW.items()
             if key not in ('start_at', 'finish_at')}
    with pytest.raises(InputProblem, match='job_window_required'):
        parse_roster(roster(job('a', facts=facts)), SCOPE, CLOCK)


def test_job_level_window_fields_are_merged_into_facts():
    raw = job('a')
    raw['start_at'] = raw['facts'].pop('start_at')
    raw['finish_at'] = raw['facts'].pop('finish_at')
    _, _, entries = parse_roster(roster(raw), SCOPE, CLOCK)
    facts = entries[0][0].request.facts
    assert facts['start_at'].isoformat() == WINDOW['start_at'].replace('Z', '+00:00')
    assert facts['finish_at'].isoformat() == WINDOW['finish_at'].replace('Z', '+00:00')


def test_reversed_window_is_rejected_by_shared_intake():
    bad_facts = dict(WINDOW, start_at='2030-06-05T16:00:00Z',
                     finish_at='2030-06-05T15:00:00Z')
    with pytest.raises(InputProblem, match='install_window_reversed'):
        parse_roster(roster(job('a', facts=bad_facts)), SCOPE, CLOCK)


def test_empty_and_oversized_job_queues_are_rejected():
    with pytest.raises(InputProblem, match='jobs_requires_1_to_100_entries'):
        parse_roster(roster(), SCOPE, CLOCK)
    oversized = roster(*(job(f'job-{index}') for index in range(101)))
    with pytest.raises(InputProblem, match='jobs_requires_1_to_100_entries'):
        parse_roster(oversized, SCOPE, CLOCK)
