from ..install_brief.contracts import InputProblem, instant, key
from ..install_brief.service import parse
from ..settings import REQUEST_FIELDS
from .contracts import NORMAL, PANEL_KINDS, PRIORITIES, RosterJob


ROSTER_FIELDS = dict(REQUEST_FIELDS)


def _job_entry(raw, index, at_text):
    if not isinstance(raw, dict):
        raise InputProblem('expected_object', f'jobs[{index}]')
    unknown = sorted(set(raw) - {'id', 'label', 'urgency', 'panel_kind', 'facts',
                                 'start_at', 'finish_at', 'text'})
    if unknown:
        raise InputProblem('unknown_roster_job_field', unknown[0])
    identity = key(raw.get('id'), f'jobs[{index}].id')
    urgency = raw.get('urgency', NORMAL)
    if urgency not in PRIORITIES:
        raise InputProblem('unknown_urgency', f'jobs[{index}].urgency')
    panel_kind = raw.get('panel_kind', 'standard')
    if panel_kind not in PANEL_KINDS:
        raise InputProblem('unknown_panel_kind', f'jobs[{index}].panel_kind')
    facts = raw.get('facts', {})
    if not isinstance(facts, dict):
        raise InputProblem('expected_object', f'jobs[{index}].facts')
    # Window fields may sit at job level for readability; merge them into facts
    # so the existing intake validation and quiet-hours checks stay authoritative.
    for field in ('start_at', 'finish_at'):
        if field in raw:
            if field in facts:
                raise InputProblem('duplicate_window_field', f'jobs[{index}].{field}')
            facts = dict(facts, **{field: raw[field]})
    payload = {
        'subject': 'roster-desk',
        'estate': None,
        'at': at_text,
        'text': raw.get('text', ''),
        'facts': facts,
        'limit': 30,
    }
    return identity, raw.get('label', identity), urgency, panel_kind, payload, facts


def parse_roster(payload, scope, at):
    if not isinstance(payload, dict):
        raise InputProblem('expected_object', 'roster')
    unknown = sorted(set(payload) - {'roster_id', 'estate', 'subject', 'at', 'jobs'})
    if unknown:
        raise InputProblem('unknown_roster_field', unknown[0])
    roster_id = key(payload.get('roster_id'), 'roster_id')
    at_text = payload['at'] if 'at' in payload else at.isoformat()
    moment = instant(at_text, 'at')
    raw_jobs = payload.get('jobs')
    if not isinstance(raw_jobs, list) or not 1 <= len(raw_jobs) <= 100:
        raise InputProblem('jobs_requires_1_to_100_entries', 'jobs')
    parsed = []
    seen = set()
    for index, raw in enumerate(raw_jobs):
        identity, label, urgency, panel_kind, job_payload, facts = _job_entry(raw, index, at_text)
        if identity in seen:
            raise InputProblem('duplicate_job_in_roster', f'jobs[{index}].id')
        seen.add(identity)
        job_payload['estate'] = scope
        request = parse(job_payload, ROSTER_FIELDS)
        if 'start_at' not in request.facts or 'finish_at' not in request.facts:
            raise InputProblem('job_window_required', f'jobs[{index}].start_at')
        parsed.append((RosterJobInput(identity, label, urgency, panel_kind, request), facts))
    return roster_id, moment, tuple(parsed)


class RosterJobInput:
    __slots__ = ('identity', 'label', 'urgency', 'panel_kind', 'request')

    def __init__(self, identity, label, urgency, panel_kind, request):
        self.identity = identity
        self.label = label
        self.urgency = urgency
        self.panel_kind = panel_kind
        self.request = request

    def as_job(self, findings):
        return RosterJob(
            identity=self.identity,
            label=self.label,
            urgency=self.urgency,
            panel_kind=self.panel_kind,
            start_at=self.request.facts['start_at'],
            finish_at=self.request.facts['finish_at'],
            findings=tuple(findings),
        )
