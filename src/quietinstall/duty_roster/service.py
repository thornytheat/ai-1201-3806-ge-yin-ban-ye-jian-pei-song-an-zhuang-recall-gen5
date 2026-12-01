from .contracts import (
    Assignment,
    RosterPlan,
    SPECIAL,
    eligible_findings,
    handover_ready,
    overlaps,
    rejection_summary,
    special_panel_skill,
    veteran,
)


# Rank weights express the desk policy on top of the three-channel recall
# strength: veteran crews and crews that can complete the property handover
# alone are preferred because they reduce night-time coordination work.
VETERAN_WEIGHT = 10.0
HANDOVER_WEIGHT = 4.0


def crew_score(finding):
    row = finding.candidate.row
    score = finding.candidate.strength
    if veteran(row):
        score += VETERAN_WEIGHT
    if handover_ready(row):
        score += HANDOVER_WEIGHT
    return score


def reserve_specialists(findings, job):
    """For standard work, keep special-panel veterans available for rush work."""
    if job.panel_kind == SPECIAL:
        return findings
    generalists = [
        item for item in findings
        if not special_panel_skill(item.candidate.row)
    ]
    return generalists or findings


def rank_crew(job):
    pool = reserve_specialists(eligible_findings(job.findings), job)
    ranked = sorted(
        pool,
        key=lambda item: (-crew_score(item), item.candidate.identity),
    )
    if job.panel_kind == SPECIAL:
        # Special-panel rush work must prefer the trained specialists first,
        # then veteran generalists, then the remaining admissible crews.
        ranked.sort(
            key=lambda item: (
                0 if special_panel_skill(item.candidate.row) else 1,
                0 if veteran(item.candidate.row) else 1,
                -crew_score(item),
                item.candidate.identity,
            )
        )
    return ranked


def assignment_reason(finding):
    row = finding.candidate.row
    reasons = []
    if special_panel_skill(row):
        reasons.append('special-panel-specialist')
    if veteran(row):
        reasons.append('veteran')
    if handover_ready(row):
        reasons.append('property-handover-ready')
    if not reasons:
        reasons.append('admissible-recall-match')
    return '+'.join(reasons)


class Occupancy:
    """Crew time windows already taken by fixed or freshly assigned work."""

    def __init__(self):
        self._windows = {}

    def take(self, crew_id, start, finish):
        self._windows.setdefault(crew_id, []).append((start, finish))

    def free(self, crew_id, start, finish):
        return all(
            not overlaps(start, finish, taken_start, taken_finish)
            for taken_start, taken_finish in self._windows.get(crew_id, ())
        )


def build_plan(jobs, locked=()):
    ordered = sorted(jobs, key=lambda job: (job.tier, job.identity))
    occupancy = Occupancy()
    assignments = []
    manual = []
    conflicts = []

    job_windows = {job.identity: (job.start_at, job.finish_at) for job in jobs}
    for assignment in locked:
        window = assignment_window(assignment, job_windows)
        if window is None:
            # A signed-off job that left the queue still pins the crew through
            # the window captured at signoff; nothing else is scheduled for it.
            continue
        occupancy.take(assignment.crew_id, *window)
        if assignment.job_id in job_windows:
            assignments.append(assignment)

    for job in ordered:
        if any(item.job_id == job.identity for item in assignments):
            continue
        ranked = rank_crew(job)
        if not ranked:
            manual.append(_manual_entry(job, 'no_admissible_crew', rejection_summary(job.findings)))
            continue
        available = [
            finding
            for finding in ranked
            if occupancy.free(finding.candidate.identity, job.start_at, job.finish_at)
        ]
        if not available:
            blocked = sorted(
                {finding.candidate.identity for finding in ranked}
            )
            conflicts.append({'job_id': job.identity, 'overlapping_crews': blocked})
            manual.append(_manual_entry(job, 'all_admissible_crews_overlap',
                                        {'overlap_blocked': len(blocked)}))
            continue
        chosen = available[0]
        assignment = Assignment(
            job_id=job.identity,
            crew_id=chosen.candidate.identity,
            label=chosen.candidate.row['label'],
            reason=assignment_reason(chosen),
            score=round(crew_score(chosen), 6),
            facts=chosen.facts,
        )
        assignments.append(assignment)
        occupancy.take(assignment.crew_id, job.start_at, job.finish_at)

    assignments = tuple(sorted(assignments, key=lambda item: (item.job_id, item.crew_id)))
    manual = tuple(sorted(manual, key=lambda item: item['job_id']))
    conflicts = tuple(sorted(conflicts, key=lambda item: item['job_id']))
    evidence = {
        'jobs_total': len(jobs),
        'assigned': len(assignments),
        'manual_review': len(manual),
        'locked_kept': len(locked),
        'overlap_holds': len(conflicts),
    }
    return RosterPlan(assignments, manual, conflicts, evidence)


def assignment_window(assignment, job_windows):
    if assignment.start_at is not None and assignment.finish_at is not None:
        return assignment.start_at, assignment.finish_at
    return job_windows.get(assignment.job_id)


def _manual_entry(job, code, reasons):
    return {
        'job_id': job.identity,
        'label': job.label,
        'reason': code,
        'rejections': reasons,
        'urgency': job.urgency,
        'panel_kind': job.panel_kind,
    }
