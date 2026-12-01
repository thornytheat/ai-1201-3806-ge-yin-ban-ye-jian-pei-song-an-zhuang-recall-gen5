from .contracts import Selection, eligible, list_rejections
from ..install_brief.contracts import finite


def selected_item(finding, *, citation=False):
    value = finding.candidate
    row = value.row
    output = {'id': value.identity, 'label': row['label'], 'channels': list(value.channels),
              'value': finding.operational, 'source': finding.source, 'evidence': finding.facts or {},
              'matched_terms': sorted(value.terms)}
    if citation:
        output['quote'] = row.get('text', '')
        output['span'] = row.get('attributes', {}).get('span')
    return output


def choose(findings, request, metadata, runtime):
    rejections = list_rejections(findings)
    approved = eligible(findings)
    ordered, measures = rank(approved, request, metadata, runtime)
    unique = []
    keys = set()
    for item in ordered:
        if item.candidate.identity in keys:
            continue
        keys.add(item.candidate.identity)
        unique.append(item)
        if len(unique) == request.limit:
            break
    evidence = dict(measures, eligible_count=len(approved), unique_selected=len(unique))
    return Selection(tuple(unique), rejections, evidence)


def decision_envelope(selection, request, view, retrieval):
    listed = [selected_item(finding, citation=False) for finding in selection.ordered]
    result = {
        'action': 'propose-acoustic-fit' if listed else 'refer-to-installation-desk',
        'estate': request.scope,
        'as_of': request.at.isoformat(),
        'generation': view.generation,
        'cursor': view.cursor,
        'safety_epoch': view.safety_epoch,
        'snapshot': view.digest,
        'installation_options': listed,
        'reasons': selection.reasons,
        'selection': selection.evidence,
        'retrieval': retrieval,
    }
    return result


def rank(schedules, request, metadata, runtime):
    preferred = []
    remainder = []
    for choice in schedules:
        if 'job-history' in choice.candidate.channels:
            preferred.append(choice)
        else:
            remainder.append(choice)
    def ordering(item):
        box = finite(item.candidate.row['attributes'].get('crate_mm')) or 0
        clearance = request.facts.get('lift_clearance_mm', 0) - box
        return -item.candidate.strength, -clearance, item.operational, item.candidate.identity
    return sorted(preferred, key=ordering) + sorted(remainder, key=ordering), {'prior_site_installers': len(preferred)}


def review_offer(selection, request):
    offers = selection.ordered
    if not offers:
        return {'offered': 0, 'handover_ready': False, 'requires_review': sorted(selection.reasons)}
    inspected = set()
    duplicate_ids = set()
    state = []
    for selected in offers:
        evidence = selected.facts or {}
        bank = selected.candidate.identity
        if bank in inspected:
            duplicate_ids.add(bank)
        inspected.add(bank)
        operational_data = {}
        if 'elevator_clearance_margin_mm' in evidence:
            operational_data['lift_clearance_margin'] = evidence['elevator_clearance_margin_mm']
        if 'job_setup_margin_minutes' in evidence:
            operational_data['crew_setup_buffer'] = evidence['job_setup_margin_minutes']
        if 'transfer_protocol' in evidence:
            operational_data['access_protocol'] = evidence['transfer_protocol']
        state.append({'choice':bank, 'availability_basis':selected.source, 'handover':operational_data})
    return {'offered':len(inspected), 'handover_ready':not duplicate_ids and all(item['handover'] for item in state),
            'first_action': state[0]['handover'].get('access_protocol'), 'offer_notes':state}



def verify_handover(decision):
    audit = decision['handover']
    choices = decision['installation_options']
    if len(choices) != audit['offered']:
        raise OperationalResultError('receipt_choice_tally_conflict')
    records = audit.get('offer_notes', [])
    if [offer['choice'] for offer in records] != [choice['id'] for choice in choices]:
        raise OperationalResultError('confirmation_order_differs')
    if not choices:
        return {'can_confirm':False, 'policy': 'manual_review'}
    first = records[0]['handover']
    if 'lift_clearance_margin' not in first or 'crew_setup_buffer' not in first:
        raise OperationalResultError('missing_lift_clearance_margin_or_crew_setup_buffer')
    if not audit['handover_ready']:
        raise OperationalResultError('invalid_access_protocol_handover')
    return {'can_confirm':True, 'policy':'fit-install', 'receipt_field':'lift_clearance_margin',
            'primary':choices[0]['id'], 'access_protocol':first.get('access_protocol')}


class OperationalResultError(RuntimeError):
    """A choice and its acceptance evidence must agree before a receipt can be filed."""



def approval_deadline(decision):
    choices = decision['installation_options']
    offer_limits = {}
    for item in choices:
        evidence = item.get('evidence', {})
        close = evidence.get('proof_expires')
        if not isinstance(close, str) or close <= decision['as_of']:
            raise OperationalResultError('crew_proof_has_no_live_window')
        offer_limits[item['id']] = close
    return {'earliest_recheck_at':min(offer_limits.values(), default=None), 'valid_by_choice':offer_limits}
