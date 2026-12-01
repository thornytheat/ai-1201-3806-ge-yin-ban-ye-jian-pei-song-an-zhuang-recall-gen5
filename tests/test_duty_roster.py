from datetime import datetime, timezone

from quietinstall.duty_roster.contracts import (
    Assignment,
    RosterJob,
    overlaps,
)
from quietinstall.duty_roster.service import build_plan, rank_crew
from quietinstall.panel_neighborhood.contracts import Candidate
from quietinstall.quiet_hours.contracts import Finding


def at(hour, minute=0):
    return datetime(2030, 6, 5, hour, minute, tzinfo=timezone.utc)


def crew(identity, *, veteran=False, handover=False, special=False):
    return {
        'id': identity,
        'label': f'crew {identity}',
        'scope': 'orchard-court',
        'terms': [],
        'attributes': {
            'veteran': veteran,
            'property_handover_ready': handover,
            'special_panel': special,
        },
    }


def finding(identity, *, strength=1.0, eligible=True, reason='admissible', **attrs):
    row = crew(identity, **attrs)
    candidate = Candidate(row=row, strength=strength, channels=('nearby',), terms=frozenset())
    return Finding(candidate=candidate, eligible=eligible, reason=reason,
                   facts={'planned_start': 'x'} if eligible else None)


def job(identity, start, finish, *, urgency='normal', panel_kind='standard', findings=None):
    return RosterJob(
        identity=identity,
        label=identity,
        urgency=urgency,
        panel_kind=panel_kind,
        start_at=start,
        finish_at=finish,
        findings=tuple(findings or []),
    )


def assigned(plan, job_id):
    matches = [item for item in plan.assignments if item.job_id == job_id]
    assert len(matches) == 1
    return matches[0]


def test_special_rush_job_ranks_specialist_veteran_first():
    rush = job('rush', at(15), at(16), urgency='urgent', panel_kind='special', findings=[
        finding('crew-general', veteran=True),
        finding('crew-special', special=True),
        finding('crew-special-vet', special=True, veteran=True, handover=True),
    ])
    ranked = [item.candidate.identity for item in rank_crew(rush)]
    assert ranked == ['crew-special-vet', 'crew-special', 'crew-general']


def test_standard_job_reserves_special_panel_specialists_for_rush_work():
    plain = job('plain', at(14), at(15), panel_kind='standard', findings=[
        finding('crew-special-vet', special=True, veteran=True, strength=9.0),
        finding('crew-general', strength=1.0),
    ])
    ranked = [item.candidate.identity for item in rank_crew(plain)]
    assert ranked == ['crew-general']


def test_standard_job_falls_back_to_specialist_when_no_generalist_is_admissible():
    plain = job('plain', at(14), at(15), panel_kind='standard', findings=[
        finding('crew-special-vet', special=True, veteran=True),
    ])
    ranked = [item.candidate.identity for item in rank_crew(plain)]
    assert ranked == ['crew-special-vet']


def test_veteran_and_handover_break_ties_before_plain_recall_strength():
    plain = job('plain', at(14), at(15), findings=[
        finding('crew-new', strength=5.0),
        finding('crew-vet', strength=1.0, veteran=True),
        finding('crew-handover', strength=1.0, handover=True),
    ])
    ranked = [item.candidate.identity for item in rank_crew(plain)]
    assert ranked[0] == 'crew-vet'
    assert ranked[1] == 'crew-handover'
    assert ranked[2] == 'crew-new'


def test_rush_special_is_planned_before_standard_jobs_even_when_listed_later():
    shared = [finding('crew-special-vet', special=True, veteran=True, handover=True),
              finding('crew-general')]
    plain = job('plain', at(15), at(16), panel_kind='standard', findings=shared)
    rush = job('rush', at(15), at(16), urgency='urgent', panel_kind='special', findings=shared)
    plan = build_plan([plain, rush])
    assert assigned(plan, 'rush').crew_id == 'crew-special-vet'
    assert assigned(plan, 'plain').crew_id == 'crew-general'


def test_overlapping_windows_never_land_on_the_same_crew():
    findings = [finding('crew-a'), finding('crew-b')]
    first = job('job-a', at(14), at(15), findings=findings)
    second = job('job-b', at(14, 30), at(16), findings=findings)
    plan = build_plan([first, second])
    crews = {assigned(plan, 'job-a').crew_id, assigned(plan, 'job-b').crew_id}
    assert crews == {'crew-a', 'crew-b'}


def test_touching_window_boundaries_do_not_conflict():
    assert overlaps(at(14), at(15), at(15), at(16)) is False
    findings = [finding('crew-a')]
    first = job('job-a', at(14), at(15), findings=findings)
    second = job('job-b', at(15), at(16), findings=findings)
    plan = build_plan([first, second])
    assert assigned(plan, 'job-a').crew_id == 'crew-a'
    assert assigned(plan, 'job-b').crew_id == 'crew-a'


def test_job_without_admissible_crew_goes_manual_but_other_jobs_still_assign():
    blocked = job('blocked', at(14), at(15), findings=[
        finding('crew-x', eligible=False, reason='installer_not_qualified'),
    ])
    normal = job('normal', at(15), at(16), findings=[finding('crew-a')])
    plan = build_plan([blocked, normal])
    assert plan.manual[0]['job_id'] == 'blocked'
    assert plan.manual[0]['reason'] == 'no_admissible_crew'
    assert plan.manual[0]['rejections'] == {'installer_not_qualified': 1}
    assert assigned(plan, 'normal').crew_id == 'crew-a'


def test_when_every_admissible_crew_overlaps_the_job_waits_for_manual_desk():
    findings = [finding('crew-a'), finding('crew-b')]
    first = job('first', at(14), at(16), findings=findings)
    second = job('second', at(14, 30), at(15, 30), findings=findings)
    third = job('third', at(14, 45), at(15, 15), findings=findings)
    plan = build_plan([first, second, third])
    manual = {item['job_id']: item for item in plan.manual}
    assert 'third' in manual
    assert manual['third']['reason'] == 'all_admissible_crews_overlap'
    assert plan.conflicts[0]['overlapping_crews'] == ['crew-a', 'crew-b']
    assert len(plan.assignments) == 2


def test_locked_signoff_keeps_crew_and_window_during_replanning():
    findings = [finding('crew-a', veteran=True), finding('crew-b')]
    locked_job = job('locked', at(14), at(15), findings=findings)
    new_job = job('new', at(14, 30), at(15, 30), findings=findings)
    locked = Assignment(job_id='locked', crew_id='crew-a', label='crew crew-a',
                        reason='veteran', score=11.0, facts=None, locked=True)
    plan = build_plan([locked_job, new_job], locked=(locked,))
    kept = assigned(plan, 'locked')
    assert kept.locked is True
    assert kept.crew_id == 'crew-a'
    # crew-a is occupied by the locked window, so the new job takes crew-b
    # even though crew-a ranks higher.
    assert assigned(plan, 'new').crew_id == 'crew-b'


def test_locked_crew_blocks_only_overlapping_new_work():
    findings = [finding('crew-a', veteran=True), finding('crew-b')]
    locked_job = job('locked', at(14), at(15), findings=findings)
    later_job = job('later', at(15), at(16), findings=findings)
    locked = Assignment(job_id='locked', crew_id='crew-a', label='crew crew-a',
                        reason='veteran', score=11.0, facts=None, locked=True)
    plan = build_plan([locked_job, later_job], locked=(locked,))
    assert assigned(plan, 'later').crew_id == 'crew-a'


def test_locked_window_still_blocks_crew_after_the_job_leaves_the_queue():
    findings = [finding('crew-a', veteran=True), finding('crew-b')]
    newcomer = job('newcomer', at(14, 30), at(15, 30), findings=findings)
    locked = Assignment(job_id='gone', crew_id='crew-a', label='crew crew-a',
                        reason='veteran', score=11.0, facts=None, locked=True,
                        start_at=at(14), finish_at=at(15))
    plan = build_plan([newcomer], locked=(locked,))
    # The departed job is not rescheduled, but its signed window still pins
    # crew-a, so the overlapping newcomer must take the other crew.
    assert all(item.job_id != 'gone' for item in plan.assignments)
    assert assigned(plan, 'newcomer').crew_id == 'crew-b'


def test_plan_is_stable_when_jobs_arrive_in_any_order():
    findings = [finding('crew-a'), finding('crew-b')]
    jobs = [
        job('job-b', at(14, 30), at(16), findings=findings),
        job('job-a', at(14), at(15), findings=findings),
    ]
    first = build_plan(jobs)
    second = build_plan(list(reversed(jobs)))
    keyed = lambda plan: sorted((item.job_id, item.crew_id) for item in plan.assignments)
    assert keyed(first) == keyed(second)
