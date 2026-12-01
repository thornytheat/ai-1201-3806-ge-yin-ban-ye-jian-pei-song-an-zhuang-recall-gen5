from datetime import datetime, timezone
from dataclasses import replace
from .contracts import InputProblem, Request, checked_facts, instant, key, tokenize


def parse(payload, fields, *, clock=None):
    if not isinstance(payload, dict):
        raise InputProblem('expected_object', 'request')
    allowed = {'text', 'subject', 'estate', 'at', 'facts', 'limit', 'conversation', 'request_id'}
    if extra := sorted(payload.keys() - allowed):
        raise InputProblem('unknown_request_field', extra[0])
    text = payload.get('text', '')
    if not isinstance(text, str) or len(text) > 1000:
        raise InputProblem('invalid_query_length', 'text')
    scope = key(payload.get('estate'), 'estate')
    subject = key(payload.get('subject'), 'subject')
    at = instant(payload['at']) if 'at' in payload else (clock or datetime.now(timezone.utc))
    limit = payload.get('limit', 5)
    if type(limit) is not int or not 1 <= limit <= 30:
        raise InputProblem('limit_out_of_range', 'limit')
    conversation = payload.get('conversation')
    request_id = payload.get('request_id')
    if conversation is not None:
        key(conversation, 'conversation')
    if request_id is not None:
        key(request_id, 'request_id')
    facts = checked_facts(payload.get('facts', {}), fields)
    apply_operational_fact_limits(facts, at)
    return Request(
        text, subject, scope, at, tokenize(text),
        facts,
        limit, conversation, request_id,
    )


def with_context(current, earlier_text):
    inherited = tuple(term for term in tokenize(earlier_text) if not term.excluded)
    return replace(current, terms=(*inherited, *current.terms))


def eligible_terms(request):
    forbidden = {term.value for term in request.terms if term.excluded}
    included = tuple(dict.fromkeys(term.value for term in request.terms if not term.excluded))
    return tuple(part for part in included if part not in forbidden), forbidden


def apply_operational_fact_limits(facts, moment):
    panel_mm = facts.get('panel_mm')
    if panel_mm is not None and not 1 <= panel_mm <= 6000:
        raise InputProblem('outside_panel_mm_range', 'panel_mm')
    lift_clearance_mm = facts.get('lift_clearance_mm')
    if lift_clearance_mm is not None and not 1 <= lift_clearance_mm <= 6000:
        raise InputProblem('outside_lift_clearance_mm_range', 'lift_clearance_mm')
    max_drive = facts.get('max_drive')
    if max_drive is not None and not 0 <= max_drive <= 100:
        raise InputProblem('outside_max_drive_range', 'max_drive')
    easting = facts.get('easting')
    if easting is not None and not -10000 <= easting <= 10000:
        raise InputProblem('outside_easting_range', 'easting')
    northing = facts.get('northing')
    if northing is not None and not -10000 <= northing <= 10000:
        raise InputProblem('outside_northing_range', 'northing')
    lower = facts.get('start_at')
    upper = facts.get('finish_at')
    if upper is not None and upper <= (lower or moment):
        raise InputProblem('install_window_reversed', 'finish_at')
    if ('easting' in facts) != ('northing' in facts):
        raise InputProblem('install_position_incomplete', 'easting')


def classified_intent(request):
    return 'travel-assisted' if 'easting' in request.facts else 'skill-directory-only'
