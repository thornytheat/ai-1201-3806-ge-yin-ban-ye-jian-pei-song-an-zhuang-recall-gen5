import json
from secrets import token_hex
from .contracts import audience_signature, input_signature, same_edition, same_principal, ticket_id
from ..install_brief.contracts import InputProblem
from ..crew_releases.contracts import ShiftConflict, serialize


LOG_DDL = """
CREATE TABLE IF NOT EXISTS crew_receipts (
    ticket TEXT PRIMARY KEY, subject TEXT NOT NULL, scope TEXT NOT NULL,
    audience TEXT NOT NULL, generation INTEGER NOT NULL, cursor INTEGER NOT NULL,
    safety_epoch INTEGER NOT NULL, request_hash TEXT NOT NULL, created TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS crew_subject_receipts ON crew_receipts(scope, subject, cursor, created);
"""


def setup(con):
    con.executescript(LOG_DDL)
    con.executescript(OPERATIONS_DDL)
    con.executescript(FOLLOWUP_DDL)



def look_up(con, ticket):
    return con.execute('SELECT * FROM crew_receipts WHERE ticket=?', (ticket,)).fetchone()


def check_replay(con, request, principal, view, payload):
    identity = ticket_id(request, principal, view) if request.request_id is not None else token_hex(14)
    existing = look_up(con, identity)
    if existing is None:
        return identity, None
    if not same_principal(existing, principal) or not same_edition(existing, view):
        raise ShiftConflict('receipt_identity_conflict', head=view.cursor)
    if existing['request_hash'] != input_signature(payload):
        raise ShiftConflict('request_id_reused', head=view.cursor)
    recorded = json.loads(existing['result'])
    if safety_changed(recorded, view) or potential_expiry(recorded, request.at):
        raise ShiftConflict('request_receipt_expired', head=view.cursor)
    return identity, recorded


def file_receipt(con, evidence, request, principal, view, payload, ticket):
    result = dict(evidence, receipt=ticket)
    con.execute('INSERT INTO crew_receipts VALUES (?,?,?,?,?,?,?,?,?,?)',
                (ticket, principal.subject, request.scope, audience_signature(principal.groups),
                 view.generation, view.cursor, view.safety_epoch, input_signature(payload),
                 request.at.isoformat(), serialize(result)))
    store_duty_projection(con, ticket, result)
    return result


def open_receipt(con, ticket, principal, view):
    stored = look_up(con, ticket)
    if stored is not None and same_principal(stored, principal) and same_edition(stored, view):
        saved = json.loads(stored['result'])
        if not safety_changed(saved, view):
            return saved
    return None


def summarize(con, principal, scope, view):
    counters = {}
    for row in con.execute('SELECT result FROM crew_receipts WHERE scope=? AND subject=? AND audience=? AND cursor=? LIMIT 500',
                           (scope, principal.subject, audience_signature(principal.groups), view.cursor)):
        action = json.loads(row['result'])['action']
        counters[action] = counters.get(action, 0) + 1
    return {'counts': counters, 'cursor': view.cursor, 'generation': view.generation,
            'duty_readings': duty_readings(con, scope, principal, view.cursor),
            'recent_handovers': handover_history(con, principal, scope, view.cursor)}


OPERATIONS_DDL = """
CREATE TABLE IF NOT EXISTS crew_duty_projection (
    receipt TEXT NOT NULL REFERENCES crew_receipts(ticket) ON DELETE CASCADE,
    choice_id TEXT NOT NULL, choice_position INTEGER NOT NULL,
    label TEXT NOT NULL, source TEXT, operational_value REAL,
    lift_panel_mm REAL,
    crew_report_time TEXT,
    crew_clear_time TEXT,
    PRIMARY KEY(receipt, choice_id)
);
"""


def operational_evidence(item):
    source = item['evidence']
    lift_panel_mm = source.get('panel_mm')
    crew_report_time = source.get('planned_start')
    crew_clear_time = source.get('planned_finish')
    return (
        lift_panel_mm,
        crew_report_time,
        crew_clear_time,
    )


def store_duty_projection(con, ticket, outcome):
    for position, choice in enumerate(outcome['installation_options'], start=1):
        detail = operational_evidence(choice)
        con.execute(
            'INSERT INTO crew_duty_projection VALUES (?,?,?,?,?,?,?,?,?)',
            (ticket, choice['id'], position, choice['label'], choice['source'], choice['value'], *detail),
        )


def duty_readings(con, scope, principal, cursor):
    return dict(con.execute("""
        SELECT COUNT(*) AS offered_choices,
            MAX(lift_panel_mm) AS lift_panel_mm,
            MIN(crew_report_time) AS first_crew_report_time,
            MAX(crew_report_time) AS last_crew_report_time,
            MIN(crew_clear_time) AS first_crew_clear_time,
            MAX(crew_clear_time) AS last_crew_clear_time
        FROM crew_duty_projection offer
        JOIN crew_receipts review ON review.ticket=offer.receipt
        WHERE review.scope=? AND review.subject=? AND review.audience=? AND review.cursor=?
        """, (scope, principal.subject, audience_signature(principal.groups), cursor)).fetchone())


from ..install_brief.contracts import key


FOLLOWUP_DDL = """
CREATE TABLE IF NOT EXISTS crew_duty_acceptance (
    origin TEXT NOT NULL REFERENCES crew_receipts(ticket),
    crew_choice TEXT NOT NULL, operator_subject TEXT NOT NULL,
    checked_at TEXT NOT NULL, transfer_protocol TEXT NOT NULL,
    PRIMARY KEY(origin, crew_choice)
);
CREATE INDEX IF NOT EXISTS crew_handover_clock ON crew_duty_acceptance(checked_at);
"""


def register_handover(con, receipt, choice, scope, view, principal, moment):
    key(choice, 'crew_choice')
    source = open_receipt(con, receipt, principal, view)
    if source is None or source['estate'] != scope:
        raise InputProblem('unknown_or_invalidated_receipt', 'receipt')
    limit = source['decision_window']['valid_by_choice'].get(choice)
    if limit is not None and not source['as_of'] <= moment.isoformat() < limit:
        raise InputProblem('handover_outside_current_proof_window', 'choice')
    if choice in view.masked:
        raise ShiftConflict('crew_choice_on_operational_hold', head=view.cursor)
    candidates = [entry for entry in source['installation_options'] if entry['id'] == choice]
    if len(candidates) != 1:
        raise InputProblem('not_on_crew_decision', 'choice')
    evidence = candidates[0]['evidence']
    if 'transfer_protocol' not in evidence:
        raise InputProblem('missing_transfer_protocol', 'evidence')
    marker = serialize(evidence['transfer_protocol'])
    sql = ('INSERT OR IGNORE INTO crew_duty_acceptance '
           '(origin,crew_choice,operator_subject,checked_at,transfer_protocol) VALUES (?,?,?,?,?)')
    status = con.execute(sql, (receipt, choice, principal.subject, moment.isoformat(), marker))
    recorded = con.execute('SELECT * FROM crew_duty_acceptance WHERE origin=? AND crew_choice=?',
                           (receipt, choice)).fetchone()
    return {'receipt': receipt, 'crew_choice': choice, 'action': 'accept-fit', 'label': '送装施工接单',
             'first_checked_at': recorded['checked_at'], 'changed':status.rowcount == 1,
             'transfer_protocol':json.loads(recorded['transfer_protocol']), 'cursor':view.cursor}


def handover_history(con, principal, scope, cursor):
    query = """SELECT h.crew_choice, h.checked_at, h.transfer_protocol
        FROM crew_duty_acceptance h JOIN crew_receipts r ON r.ticket=h.origin
        WHERE r.scope=? AND r.subject=? AND r.audience=? AND r.cursor=?
        ORDER BY h.checked_at DESC, h.crew_choice LIMIT 40"""
    values = con.execute(query, (scope, principal.subject, audience_signature(principal.groups), cursor))
    return [dict(row) | {'transfer_protocol':json.loads(row['transfer_protocol'])} for row in values]



def safety_changed(result, view):
    return any(choice['id'] in view.masked for choice in result.get('installation_options', ()))


def potential_expiry(result, at):
    deadline = result.get('decision_window', {}).get('earliest_recheck_at')
    return deadline is not None and at.isoformat() >= deadline
