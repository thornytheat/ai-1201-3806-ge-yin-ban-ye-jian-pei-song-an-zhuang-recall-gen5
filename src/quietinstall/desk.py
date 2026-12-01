import json
from datetime import datetime, timezone
from pathlib import Path
from .settings import REQUEST_FIELDS
from .install_brief.contracts import InputProblem, instant, key
from .install_brief.service import classified_intent, parse
from .crew_releases.service import Editions
from .crew_releases.contracts import fingerprint
from .panel_neighborhood.service import recall_channel_receipt, retrieve
from .quiet_hours.service import duty_review, evaluate
from .fitting_options.contracts import Principal
from .fitting_options.service import approval_deadline, choose, decision_envelope, review_offer, verify_handover
from .duty_roster.intake import parse_roster
from .duty_roster.service import build_plan
from .duty_roster import journal as roster_journal
from .fulfillment_log import service as journal


class Desk:
    def __init__(self, db):
        def setup_all(con):
            journal.setup(con)
            roster_journal.setup(con)

        self.editions = Editions(db, setup_all)

    def publish(self, payload):
        if not isinstance(payload, dict):
            raise InputProblem('expected_object', 'publication')
        if set(payload) - {'publication', 'expected_cursor', 'changes'}:
            raise InputProblem('unexpected_publication_field', 'publication')
        return self.editions.publish(payload)

    def status(self):
        with self.editions.connection() as con:
            return self.editions.status(con)

    def history(self):
        with self.editions.connection() as con:
            return self.editions.history(con)

    def rollback(self, generation, cursor):
        return self.editions.rollback(generation, cursor)

    def query(self, payload, principal):
        request = parse(payload, REQUEST_FIELDS)
        if request.subject != principal.subject:
            raise InputProblem('subject_mismatch', 'subject')
        if 'at' in payload and not principal.operator:
            raise InputProblem('clock_override_requires_operator', 'at')
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, request.at, request.scope)
            identity, prior = journal.check_replay(con, request, principal, view, payload)
            if prior is not None:
                return prior

            candidates, metadata = retrieve(request=request, view=view, groups=principal.groups)

            metadata['intent'] = classified_intent(request)
            metadata['source_tally'] = recall_channel_receipt(candidates, view)
            findings = evaluate(candidates, view, request, principal.groups)
            metadata['intake_review'] = duty_review(findings, request)
            chosen = choose(findings, request, metadata, {})
            decision = decision_envelope(chosen, request, view, metadata)
            decision['handover'] = review_offer(chosen, request)
            decision['handover_check'] = verify_handover(decision)
            decision['decision_window'] = approval_deadline(decision)

            return journal.file_receipt(con, decision, request, principal, view, payload, identity)

    def receipt(self, ticket, scope, principal, *, clock=None):
        key(scope, 'estate')
        key(ticket, 'receipt')
        with self.editions.connection() as con:
            moment = clock or datetime.now(timezone.utc)
            view = self.editions.view(con, moment, scope)
            saved = journal.open_receipt(con, ticket, principal, view)
            if saved is None or saved['estate'] != scope or journal.potential_expiry(saved, moment):
                raise InputProblem('unknown_or_invalidated_receipt', 'receipt')
            return saved

    def activity(self, scope, principal):
        key(scope, 'estate')
        with self.editions.connection() as con:
            view = self.editions.view(con, datetime.now(timezone.utc), scope)
            return journal.summarize(con, principal, scope, view)

    def seed(self, data_dir):
        source = Path(data_dir) / 'crew-opening.json'
        with source.open(encoding='utf-8') as stream:
            return self.publish(json.load(stream))

    def handover(self, ticket, scope, payload, principal, *, clock=None):
        key(scope, 'estate')
        key(ticket, 'receipt')
        if not principal.operator and principal.subject == 'public':
            raise InputProblem('authenticated_handover_required', 'subject')
        if not isinstance(payload, dict) or set(payload) != {'choice'}:
            raise InputProblem('expected_handover_choice', 'choice')
        moment = clock or datetime.now(timezone.utc)
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, moment, scope)
            return journal.register_handover(con, ticket, payload['choice'], scope, view, principal, moment)

    def roster(self, payload, principal, *, clock=None):
        if not principal.operator:
            raise InputProblem('operator_required', 'subject')
        moment = instant(payload['at'], 'at') if isinstance(payload, dict) and 'at' in payload \
            else (clock or datetime.now(timezone.utc))
        scope = key(payload.get('estate'), 'estate') if isinstance(payload, dict) else None
        roster_id, planned_at, entries = parse_roster(payload, scope, moment)
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, planned_at, scope)
            digest = fingerprint(payload)
            locked = roster_journal.locked_assignments(con, roster_id, scope)
            locked_jobs = {item.job_id for item in locked}

            jobs = []
            channels = []
            for item, _ in entries:
                candidates, metadata = retrieve(request=item.request, view=view,
                                                 groups=principal.groups)
                findings = evaluate(candidates, view, item.request, principal.groups)
                channels.append(metadata['channels'])
                jobs.append(item.as_job(findings))

            plan = build_plan(jobs, locked=locked)
            envelope = self._roster_envelope(plan, roster_id, scope, view, planned_at,
                                             channels, locked_jobs, digest)
            hashes = roster_journal.job_fingerprints(entries)
            saved, created = roster_journal.save_plan(
                con, roster_id, scope, view, digest, hashes, planned_at, envelope)
            saved['stored'] = created
            return saved

    def roster_receipt(self, roster_id, scope, principal, *, clock=None):
        key(scope, 'estate')
        key(roster_id, 'roster_id')
        moment = clock or datetime.now(timezone.utc)
        with self.editions.connection() as con:
            view = self.editions.view(con, moment, scope)
            plan = roster_journal.open_roster(con, roster_id, scope, view)
            if plan is None:
                raise InputProblem('unknown_or_invalidated_roster', 'roster_id')
            locked = roster_journal.locked_job_ids(con, roster_id, scope)
            plan['locked_jobs'] = sorted(locked)
            return plan

    def roster_signoff(self, roster_id, scope, payload, principal, *, clock=None):
        key(scope, 'estate')
        key(roster_id, 'roster_id')
        if not principal.operator and principal.subject == 'public':
            raise InputProblem('authenticated_handover_required', 'subject')
        if not isinstance(payload, dict) or set(payload) - {'job_id', 'choice', 'at'}:
            raise InputProblem('expected_roster_choice', 'choice')
        key(payload['job_id'], 'job_id')
        key(payload['choice'], 'choice')
        moment = instant(payload['at'], 'at') if 'at' in payload else (
            clock or datetime.now(timezone.utc))
        with self.editions.connection(write=True) as con:
            view = self.editions.view(con, moment, scope)
            return roster_journal.register_signoff(
                con, roster_id, scope, payload['job_id'], payload['choice'],
                view, principal, moment)

    @staticmethod
    def _roster_envelope(plan, roster_id, scope, view, planned_at, channels, locked_jobs, digest):
        assignments = [
            {
                'job_id': item.job_id,
                'crew_id': item.crew_id,
                'label': item.label,
                'reason': item.reason,
                'score': item.score,
                'locked': item.locked,
                'facts': item.facts,
            }
            for item in plan.assignments
        ]
        merged_channels = {}
        for tally in channels:
            for name, count in tally.items():
                merged_channels[name] = max(merged_channels.get(name, 0), count)
        return {
            'action': 'publish-duty-roster' if assignments else 'refer-to-installation-desk',
            'roster_id': roster_id,
            'estate': scope,
            'as_of': planned_at.isoformat(),
            'generation': view.generation,
            'cursor': view.cursor,
            'safety_epoch': view.safety_epoch,
            'snapshot': view.digest,
            'request_hash': digest,
            'assignments': assignments,
            'manual_review': list(plan.manual),
            'overlap_holds': list(plan.conflicts),
            'locked_jobs': sorted(locked_jobs),
            'recall_channels': merged_channels,
            'evidence': plan.evidence,
        }



def demonstration(data_dir, db):
    root = Path(data_dir)
    desk = Desk(db)
    def file(name):
        return json.loads((root / name).read_text(encoding='utf-8'))
    published = desk.seed(root)
    request = file('first-crew-request.json')
    identity = Principal(request['subject'], frozenset(('crew-desk',)), True)
    baseline = desk.query(request, identity)
    incident = desk.publish(file('crew-change-notice.json'))
    later = desk.query(request, identity)
    outcome = desk.rollback(published['generation'], incident['cursor'])
    restored = desk.query(request, identity)
    return {'opening': published, 'normal': baseline, 'incident': incident,'degraded': later,
            'switch': outcome, 'after_switch': restored}
