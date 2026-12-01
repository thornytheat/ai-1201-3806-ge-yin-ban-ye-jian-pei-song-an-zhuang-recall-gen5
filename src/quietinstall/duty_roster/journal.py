import json

from ..crew_releases.contracts import ShiftConflict, fingerprint, serialize
from ..install_brief.contracts import InputProblem, instant, key
from .contracts import Assignment


ROSTER_DDL = """
CREATE TABLE IF NOT EXISTS duty_rosters (
    roster_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    generation INTEGER NOT NULL,
    cursor INTEGER NOT NULL,
    safety_epoch INTEGER NOT NULL,
    request_hash TEXT NOT NULL,
    job_hashes TEXT NOT NULL,
    created TEXT NOT NULL,
    plan TEXT NOT NULL,
    PRIMARY KEY(roster_id, scope)
);
CREATE TABLE IF NOT EXISTS duty_roster_signoffs (
    roster_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    job_id TEXT NOT NULL,
    crew_id TEXT NOT NULL,
    label TEXT NOT NULL,
    reason TEXT NOT NULL,
    score REAL NOT NULL,
    facts TEXT,
    checked_at TEXT NOT NULL,
    operator_subject TEXT NOT NULL,
    PRIMARY KEY(roster_id, scope, job_id)
);
"""


def setup(con):
    con.executescript(ROSTER_DDL)


def _identity_keys(roster_id, scope):
    return key(roster_id, 'roster_id'), key(scope, 'scope')


def job_fingerprints(entries):
    """Hash each job's own intake so a changed job is detectable on replan."""
    hashes = {}
    for item, _ in entries:
        facts = {
            key: value.isoformat() if hasattr(value, 'isoformat') else value
            for key, value in item.request.facts.items()
        }
        hashes[item.identity] = fingerprint({
            'identity': item.identity,
            'urgency': item.urgency,
            'panel_kind': item.panel_kind,
            'facts': facts,
        })
    return hashes


def save_plan(con, roster_id, scope, view, request_hash, hashes, moment, plan):
    rid, scoped = _identity_keys(roster_id, scope)
    existing = con.execute(
        'SELECT job_hashes FROM duty_rosters WHERE roster_id=? AND scope=?',
        (rid, scoped),
    ).fetchone()
    if existing is not None:
        # Same roster id is the same night's queue: new jobs may enter and the
        # plan is recomputed, but a signed-off job keeps its original intake.
        previous = json.loads(existing['job_hashes'])
        locked = locked_job_ids(con, rid, scoped)
        for job_id in locked:
            if hashes.get(job_id) != previous.get(job_id):
                raise ShiftConflict('locked_job_input_changed', head=view.cursor)
        con.execute(
            'UPDATE duty_rosters SET generation=?, cursor=?, safety_epoch=?, '
            'request_hash=?, job_hashes=?, created=?, plan=? WHERE roster_id=? AND scope=?',
            (view.generation, view.cursor, view.safety_epoch, request_hash,
             serialize(hashes), moment.isoformat(), serialize(plan), rid, scoped),
        )
        return plan, False
    con.execute(
        'INSERT INTO duty_rosters VALUES (?,?,?,?,?,?,?,?,?)',
        (rid, scoped, view.generation, view.cursor, view.safety_epoch,
         request_hash, serialize(hashes), moment.isoformat(), serialize(plan)),
    )
    return plan, True


def open_roster(con, roster_id, scope, view):
    rid, scoped = _identity_keys(roster_id, scope)
    row = con.execute(
        'SELECT * FROM duty_rosters WHERE roster_id=? AND scope=?',
        (rid, scoped),
    ).fetchone()
    if row is None:
        return None
    if row['generation'] != view.generation or row['cursor'] != view.cursor \
            or row['safety_epoch'] != view.safety_epoch:
        raise ShiftConflict('roster_view_moved', head=view.cursor)
    return json.loads(row['plan'])


def locked_assignments(con, roster_id, scope):
    rid, scoped = _identity_keys(roster_id, scope)
    rows = con.execute(
        'SELECT * FROM duty_roster_signoffs WHERE roster_id=? AND scope=? ORDER BY job_id',
        (rid, scoped),
    ).fetchall()
    result = []
    for row in rows:
        facts = json.loads(row['facts']) if row['facts'] else None
        start = finish = None
        if facts and facts.get('planned_start') and facts.get('planned_finish'):
            start = instant(facts['planned_start'], 'planned_start')
            finish = instant(facts['planned_finish'], 'planned_finish')
        result.append(Assignment(
            job_id=row['job_id'],
            crew_id=row['crew_id'],
            label=row['label'],
            reason=row['reason'],
            score=row['score'],
            facts=facts,
            locked=True,
            start_at=start,
            finish_at=finish,
        ))
    return tuple(result)


def locked_job_ids(con, roster_id, scope):
    rid, scoped = _identity_keys(roster_id, scope)
    return {
        row['job_id']
        for row in con.execute(
            'SELECT job_id FROM duty_roster_signoffs WHERE roster_id=? AND scope=?',
            (rid, scoped),
        )
    }


def register_signoff(con, roster_id, scope, job_id, crew_id, view, principal, moment):
    rid, scoped = _identity_keys(roster_id, scope)
    plan = open_roster(con, rid, scoped, view)
    if plan is None:
        raise InputProblem('unknown_or_invalidated_roster', 'roster_id')
    matches = [item for item in plan['assignments']
               if item['job_id'] == job_id and item['crew_id'] == crew_id]
    if len(matches) != 1:
        raise InputProblem('not_on_roster_assignment', 'choice')
    if crew_id in view.masked:
        raise ShiftConflict('crew_choice_on_operational_hold', head=view.cursor)
    chosen = matches[0]
    facts = chosen.get('facts') or {}
    proof = facts.get('proof_expires')
    if proof is not None and not plan['as_of'] <= moment.isoformat() < proof:
        raise InputProblem('handover_outside_current_proof_window', 'choice')
    sql = ('INSERT OR IGNORE INTO duty_roster_signoffs '
           '(roster_id,scope,job_id,crew_id,label,reason,score,facts,checked_at,operator_subject) '
           'VALUES (?,?,?,?,?,?,?,?,?,?)')
    status = con.execute(
        sql,
        (rid, scoped, job_id, crew_id, chosen['label'], chosen['reason'],
         chosen['score'], serialize(facts) if facts else None,
         moment.isoformat(), principal.subject),
    )
    recorded = con.execute(
        'SELECT * FROM duty_roster_signoffs WHERE roster_id=? AND scope=? AND job_id=?',
        (rid, scoped, job_id),
    ).fetchone()
    return {
        'roster_id': rid,
        'estate': scoped,
        'job_id': job_id,
        'crew_choice': crew_id,
        'action': 'accept-roster-fit',
        'label': '同晚排班签收',
        'first_checked_at': recorded['checked_at'],
        'changed': status.rowcount == 1,
        'cursor': view.cursor,
    }
