from dataclasses import dataclass


URGENT = 'urgent'
NORMAL = 'normal'
PRIORITIES = frozenset((URGENT, NORMAL))

SPECIAL = 'special'
STANDARD = 'standard'
PANEL_KINDS = frozenset((SPECIAL, STANDARD))

# Job ordering: a special-panel rush order must be staffed before ordinary
# work so that crews skilled in special panels are not spent on plain jobs.
JOB_ORDER = {
    (SPECIAL, URGENT): 0,
    (STANDARD, URGENT): 1,
    (SPECIAL, NORMAL): 2,
    (STANDARD, NORMAL): 3,
}


@dataclass(frozen=True, slots=True)
class RosterJob:
    identity: str
    label: str
    urgency: str
    panel_kind: str
    start_at: object
    finish_at: object
    findings: tuple

    @property
    def tier(self):
        return JOB_ORDER[(self.panel_kind, self.urgency)]


@dataclass(frozen=True, slots=True)
class Assignment:
    job_id: str
    crew_id: str
    label: str
    reason: str
    score: float
    facts: dict | None
    locked: bool = False
    start_at: object = None
    finish_at: object = None


@dataclass(frozen=True, slots=True)
class RosterPlan:
    assignments: tuple
    manual: tuple
    conflicts: tuple
    evidence: dict


def veteran(crew_row):
    return crew_row.get('attributes', {}).get('veteran') is True


def handover_ready(crew_row):
    return crew_row.get('attributes', {}).get('property_handover_ready') is True


def special_panel_skill(crew_row):
    """Crews whose catalog marks them as special-panel specialists."""
    return crew_row.get('attributes', {}).get('special_panel') is True


def overlaps(start_a, finish_a, start_b, finish_b):
    # Half-open construction windows: touching boundaries do not conflict.
    return start_a < finish_b and start_b < finish_a


def eligible_findings(findings):
    return [finding for finding in findings if finding.eligible]


def rejection_summary(findings):
    tally = {}
    for finding in findings:
        if not finding.eligible:
            tally[finding.reason] = tally.get(finding.reason, 0) + 1
    return tally
