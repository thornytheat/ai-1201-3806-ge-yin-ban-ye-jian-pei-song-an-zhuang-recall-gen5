from copy import deepcopy

from fastapi.testclient import TestClient

from quietinstall.api import create_app


def test_duty_roster_endpoints_require_operator_token(night_desk, roster_payload, monkeypatch):
    monkeypatch.setenv('APP_OPERATOR_TOKEN', 'roster-desk-token')
    monkeypatch.setenv('APP_OPERATOR_GROUPS', 'crew-desk')
    with TestClient(create_app(night_desk.editions.path)) as client:
        schema = client.get('/openapi.json').json()
        assert '/crew/duty-roster' in schema['paths']
        assert '/crew/duty-roster/{roster_id}/accept' in schema['paths']

        denied = client.post('/crew/duty-roster', json=roster_payload)
        assert denied.status_code == 403
        headers = {'Authorization': 'Bearer roster-desk-token'}

        plan = client.post('/crew/duty-roster', json=roster_payload, headers=headers)
        assert plan.status_code == 200, plan.text
        body = plan.json()
        assert body['action'] == 'publish-duty-roster'
        assert len(body['assignments']) == 4

        receipt = client.get(
            f"/crew/duty-roster/{roster_payload['roster_id']}",
            params={'scope': roster_payload['estate']}, headers=headers,
        )
        assert receipt.status_code == 200
        assert receipt.json()['assignments'] == body['assignments']

        rush = next(item for item in body['assignments']
                    if item['job_id'] == 'job-rush-rockwool')
        accepted = client.post(
            f"/crew/duty-roster/{roster_payload['roster_id']}/accept",
            params={'scope': roster_payload['estate']},
            json={'job_id': rush['job_id'], 'choice': rush['crew_id'],
                  'at': '2030-06-05T14:05:00Z'},
            headers=headers,
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['changed'] is True

        # A newcomer triggers replan; the signed rush assignment stays locked.
        enlarged = deepcopy(roster_payload)
        enlarged['jobs'].append({
            'id': 'job-late-entry',
            'urgency': 'normal',
            'panel_kind': 'standard',
            'facts': {
                'material': 'felt', 'panel_mm': 1120, 'lift_clearance_mm': 1400,
                'start_at': '2030-06-05T15:10:00Z', 'finish_at': '2030-06-05T16:20:00Z',
                'noise_authorized': True, 'easting': 4.1, 'northing': 1.1, 'max_drive': 6,
            },
        })
        replanned = client.post('/crew/duty-roster', json=enlarged, headers=headers).json()
        kept = next(item for item in replanned['assignments']
                    if item['job_id'] == rush['job_id'])
        assert kept['crew_id'] == rush['crew_id']
        assert kept['locked'] is True
        assert replanned['locked_jobs'] == ['job-rush-rockwool']


def test_duty_roster_manual_job_is_reported_over_http(night_desk, roster_payload, monkeypatch):
    monkeypatch.setenv('APP_OPERATOR_TOKEN', 'roster-desk-token')
    monkeypatch.setenv('APP_OPERATOR_GROUPS', 'crew-desk')
    payload = deepcopy(roster_payload)
    payload['roster_id'] = 'http-manual-case'
    payload['jobs'] = [{
        'id': 'job-stranded',
        'urgency': 'urgent',
        'panel_kind': 'special',
        'facts': {
            'material': 'unobtainium', 'panel_mm': 1200, 'lift_clearance_mm': 1500,
            'start_at': '2030-06-05T15:00:00Z', 'finish_at': '2030-06-05T16:30:00Z',
            'noise_authorized': True, 'easting': 4.8, 'northing': 1.6, 'max_drive': 6,
        },
    }]
    with TestClient(create_app(night_desk.editions.path)) as client:
        response = client.post(
            '/crew/duty-roster', json=payload,
            headers={'Authorization': 'Bearer roster-desk-token'},
        )
        assert response.status_code == 200
        body = response.json()
        assert body['assignments'] == []
        assert body['manual_review'][0]['job_id'] == 'job-stranded'
        assert body['action'] == 'refer-to-installation-desk'
