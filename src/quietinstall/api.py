import hmac
import json
import os
import sqlite3

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from .fitting_options.contracts import Principal
from .crew_releases.contracts import ShiftConflict
from .install_brief.contracts import InputProblem, key
from .desk import Desk


def current_principal(authorization: str | None = Header(default=None)):
    if authorization is None:
        return Principal('public', frozenset())
    scheme, _, bearer = authorization.partition(' ')
    if scheme.casefold() != 'bearer' or not bearer:
        raise HTTPException(401, 'bearer_required')
    ops = os.getenv('APP_OPERATOR_TOKEN')
    if ops and hmac.compare_digest(bearer.encode(), ops.encode()):
        groups = frozenset(group.strip() for group in os.getenv('APP_OPERATOR_GROUPS', '').split(',') if group.strip())
        return Principal('operator', groups, True)
    raw = os.getenv('APP_READERS_JSON') or '{}'
    try:
        readers = json.loads(raw)
        for expected, profile in readers.items():
            if hmac.compare_digest(bearer.encode(), expected.encode()):
                subject = key(profile['subject'], 'subject')
                groups = profile.get('groups', [])
                if not isinstance(groups, list) or any(not isinstance(entry, str) for entry in groups):
                    raise ValueError('invalid reader groups')
                return Principal(subject, frozenset(groups))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise HTTPException(503, 'reader_configuration_invalid') from error
    raise HTTPException(401, 'credential_not_recognized')


def operator(principal: Principal = Depends(current_principal)):
    if not principal.operator:
        raise HTTPException(403, 'operator_required')
    return principal


def create_app(database=None):
    instance = FastAPI(title='隔音板夜间配送安装召回', version='1.0.0')
    api = APIRouter(prefix='/crew')

    def get_desk():
        if not hasattr(instance.state, 'desk'):
            instance.state.desk = Desk(database or os.getenv('APP_DB', 'state/quietinstall.sqlite'))
        return instance.state.desk

    @instance.exception_handler(InputProblem)
    async def invalid_input(request, error):
        status = 404 if error.code.startswith('unknown_or_invalidated') else 422
        return JSONResponse(status_code=status, content={'reason': error.code, 'field': error.field})

    @instance.exception_handler(ShiftConflict)
    async def conflict(request, error):
        return JSONResponse(status_code=409, content={'reason': error.code, 'cursor': error.head})

    @instance.exception_handler(sqlite3.OperationalError)
    async def storage_unavailable(request, error):
        return JSONResponse(status_code=503, content={'reason': 'state_temporarily_unavailable'})

    @instance.get('/health')
    def health(desk: Desk = Depends(get_desk)):
        state = desk.status()
        return dict(state, service='quietinstall', status='ready')

    @api.post('/fit-install')
    def decide(data: dict, principal: Principal = Depends(current_principal), desk: Desk = Depends(get_desk)):
        subject = data.get('subject', principal.subject)
        if not principal.operator and subject != principal.subject:
            raise HTTPException(403, 'subject_mismatch')
        actor = Principal(subject, principal.groups, principal.operator)
        return desk.query(dict(data, subject=subject), actor)

    @api.get('/receipts/{identity}')
    def receipt(identity: str, scope: str, principal: Principal = Depends(current_principal), desk: Desk = Depends(get_desk)):
        return desk.receipt(identity, scope, principal)

    @api.get('/activity')
    def activity(scope: str, principal: Principal = Depends(current_principal), desk: Desk = Depends(get_desk)):
        return desk.activity(scope, principal)

    @api.get('/publications')
    def history(auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return {'editions': desk.history()}

    @api.post('/publications', status_code=201)
    def publish(data: dict, auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return desk.publish(data)

    @api.post('/edition-switch')
    def switch(data: dict, auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return desk.rollback(data.get('generation'), data.get('expected_cursor'))

    @api.post('/receipts/{identity}/accept-fit')
    def confirm(identity: str, scope: str, data: dict, principal: Principal = Depends(current_principal),
                desk: Desk = Depends(get_desk)):
        return desk.handover(identity, scope, data, principal)

    @api.post('/duty-roster')
    def duty_roster(data: dict, auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return desk.roster(data, auth)

    @api.get('/duty-roster/{roster_id}')
    def duty_roster_receipt(roster_id: str, scope: str, auth: Principal = Depends(operator),
                            desk: Desk = Depends(get_desk)):
        return desk.roster_receipt(roster_id, scope, auth)

    @api.post('/duty-roster/{roster_id}/accept')
    def duty_roster_accept(roster_id: str, scope: str, data: dict,
                           auth: Principal = Depends(operator), desk: Desk = Depends(get_desk)):
        return desk.roster_signoff(roster_id, scope, data, auth)

    instance.include_router(api)
    return instance


app = create_app()
