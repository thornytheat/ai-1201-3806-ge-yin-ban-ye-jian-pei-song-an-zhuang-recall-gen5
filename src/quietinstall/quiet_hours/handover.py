from dataclasses import replace
from .contracts import clean_time


def handover_facts(finding, request):
    catalog = finding.candidate.row['attributes']

    carton_clearance = request.facts['lift_clearance_mm'] - catalog['crate_mm']
    arrival = request.facts.get('start_at', request.at)
    finish = request.facts['finish_at']
    setup_margin = (finish - arrival).total_seconds()/60 - catalog['setup_minutes']
    expiry = clean_time(catalog['permit_until'], 'permit_until')
    hours = (expiry - finish).total_seconds()/3600
    clearance = 'request-lift-spotter' if carton_clearance <= 80 else 'normal-lift-transfer'
    return dict(finding.facts, elevator_clearance_margin_mm=carton_clearance,
                job_setup_margin_minutes=setup_margin, entry_permit_headroom_hours=round(hours, 2), transfer_protocol=clearance)



def attach_handover(finding, request):
    if not finding.eligible:
        return finding
    facts = handover_facts(finding, request)
    return replace(finding, facts=facts)


def explain_limits(findings):
    descriptions = []
    for inspected in findings:
        if not inspected.eligible:
            descriptions.append(inspected.reason)
    return tuple(sorted(set(descriptions)))


from datetime import timedelta


def proof_end(row, request):
    anchor = request.at
    expires = anchor + timedelta(minutes=45)
    event = 'desk-recheck-period'
    that = row.get('attributes', {})
    stops = [('valid_until', row.get('valid_until'), 'published-effective-window')]
    stops.append(('permit_until', that.get('permit_until'), 'crew-permit-expiry'))
    for field, raw, explanation in stops:
        if raw is None:
            continue
        time = clean_time(raw, field)
        if time is None:
            return None, 'invalid_proof_expiry'
        if time < expires:
            expires, event = time, explanation
    if expires <= anchor:
        return None, event
    return expires, event


def validity_evidence(finding, request):
    if not finding.eligible:
        return finding
    closes, explanation = proof_end(finding.candidate.row, request)
    if closes is None:
        return replace(finding, eligible=False, reason=explanation, facts=None)
    payload = dict(finding.facts or {}, proof_expires=closes.isoformat(), proof_boundary=explanation)
    return replace(finding, facts=payload)
