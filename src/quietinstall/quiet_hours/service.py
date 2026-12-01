from .handover import attach_handover, validity_evidence
from .contracts import Finding, clean_time, number, private_groups, supports
from ..panel_neighborhood.contracts import reachable


def admit(candidate, view, request, groups):
    row = candidate.row
    if candidate.identity in view.masked:
        return Finding(candidate, False, 'operational_hold')
    if not reachable(row, request):
        return Finding(candidate, False, 'outside_effective_scope')
    required = private_groups(row)
    if required and required.isdisjoint(groups):
        return Finding(candidate, False, 'restricted_material')
    attributes = row.get('attributes', {})
    reason, value, evidence = check(attributes, request.facts, request.at)
    if reason:
        return Finding(candidate, False, reason)
    return attach_handover(Finding(candidate, True, 'admissible', value, 'catalog', evidence), request)


def evaluate(candidates, view, request, groups):
    return [validity_evidence(admit(candidate, view, request, groups), request) for candidate in candidates]


def check(team, job, at):
    board, material = job.get('panel_mm'), job.get('material')
    if material is None or not supports(team, material, 'materials'):
        return 'installer_not_qualified', None, None
    elevator = job.get('lift_clearance_mm')
    box = number(team, 'crate_mm', minimum=1, maximum=6000)
    if elevator is None or board is None or box is None or not 0 < board <= box <= elevator:
        return 'panel_cannot_clear_lift', None, None
    permit = clean_time(team.get('permit_until'), 'permit_until')
    starts = job.get('start_at', at)
    finish = job.get('finish_at')
    quiet = team.get('quiet_approved')
    if finish is None or starts >= finish or starts < at or permit is None or permit <= finish:
        return 'crew_permit_does_not_cover_job', None, None
    local_start = (starts.hour + 8) % 24
    local_finish = (finish.hour + 8) % 24
    quiet_window = local_start >= 21 or local_start < 7 or local_finish < 7 or local_finish >= 21
    if quiet_window and (quiet is not True or job.get('noise_authorized') is not True):
        return 'building_quiet_period', None, None
    estimate = number(team, 'setup_minutes', maximum=480)
    if estimate is None or (finish - starts).total_seconds() < estimate * 60:
        return 'not_enough_install_time', None, None
    return None, estimate, {'planned_start': starts.isoformat(), 'planned_finish': finish.isoformat(), 'panel_mm': board}



def duty_review(findings, request):
    count = {}
    for finding in findings:
        if not finding.eligible:
            count[finding.reason] = count.get(finding.reason, 0) + 1
    result = {'observed':len(findings), 'admissible':len(findings)-sum(count.values())}
    if result['admissible']:
        return result
    missing = []
    intake = request.facts
    if 'material' not in intake:
        missing.append('material')
    if 'panel_mm' not in intake:
        missing.append('panel_mm')
    if 'lift_clearance_mm' not in intake:
        missing.append('lift_clearance_mm')
    highest = min(count, key=lambda reason: (-count[reason], reason), default='no_live_candidate')
    result.update(top_blocker=highest, unresolved_fields=missing, operator_action='请补齐面板材质、成品长边与货梯净长')
    return result
