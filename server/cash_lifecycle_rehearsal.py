"""Explicit synthetic-only cash lifecycle, no real register or fiscal domain writes."""
from datetime import datetime
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,StrictBool,StrictInt
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from core.cash_lifecycle_candidate import checked_command,step
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope
from server.cash_lifecycle_candidate import _hash
from server.invoice_issuance_rehearsal import _require_test_database
router=APIRouter(prefix='/api/v1/cash-lifecycle-rehearsals',tags=['synthetic cash lifecycle rehearsal'])
LABEL='TESTKASSE - KEINE BUCHUNG'
MAX_EVENTS=1000
ZERO='0'*64
CLOSED={'open':False,'card_only':False,'balance_cents':0,'shift_id':None}

class Event(BaseModel):
    model_config=ConfigDict(extra='forbid')
    operation_id:str
    expected_revision:StrictInt
    confirmed_rehearsal:StrictBool
    command:dict

def _uuid(value):
    if type(value) is not str or str(UUID(value))!=value or UUID(value).version!=4:raise ValueError
    return value

def _auth(conn,ctx,request,write):
    if ctx.role not in ('owner','admin'):raise HTTPException(403,'Cash rehearsal administrator required')
    cfg=request.app.state.db.config
    if not cfg.cash_lifecycle_rehearsal_pilot or _scope(ctx) not in cfg.cash_lifecycle_test_scopes:raise HTTPException(404,'Cash rehearsal unavailable')
    _require_test_database(conn)
    _authorize(conn,ctx,request,write=write,permission_prefix='cash_lifecycle_rehearsal')
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(f"sortware.cash-rehearsal:{ctx.tenant_id}:{ctx.company_id}",))

def _chain(conn,ctx,register):
    rows=conn.execute('SELECT * FROM cash_lifecycle_rehearsal_events WHERE tenant_id=%s AND company_id=%s AND register_id=%s ORDER BY revision LIMIT %s',(*_scope(ctx),register,MAX_EVENTS+1)).fetchall()
    if len(rows)>MAX_EVENTS:raise ValueError
    state=None;previous=ZERO
    for rev,row in enumerate(rows,1):
        p=row['payload']
        if (type(p) is not dict or set(p)!={'synthetic_rehearsal','label','tenant_id','company_id','register_id','revision','actor_id','operation_id','shift_id','kind','command','state','result','occurred_at','prev_sha256'} or p['synthetic_rehearsal'] is not True or p['label']!=LABEL
            or (p['tenant_id'],p['company_id'])!=_scope(ctx) or p['register_id']!=register or p['actor_id']!=str(row['actor_id']) or p['operation_id']!=str(row['operation_id']) or p['revision']!=rev or row['revision']!=rev or p['kind']!=p['command']['kind'] or row['prev_sha256']!=previous or p['prev_sha256']!=previous or row['event_sha256']!=_hash(p)
            or row['request_sha256']!=_hash([register,rev-1,p['command'],p['actor_id']])):raise ValueError
        _uuid(p['operation_id']);_uuid(p['shift_id'])
        if datetime.fromisoformat(p['occurred_at']).utcoffset() is None:raise ValueError
        state,result=step(state,p['command'],p['shift_id'])
        if (state,result)!=(p['state'],p['result']):raise ValueError
        previous=row['event_sha256']
    return rows,state,previous

def _reply(data):return JSONResponse(data,headers={'Cache-Control':'no-store'})

@router.get('/eligibility')
def eligibility(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,False)
        return _reply({'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'actor_id':ctx.user_id,'eligible':True,'synthetic_rehearsal':True,'label':LABEL})

@router.get('/{register_id}')
def view(register_id:str,request:Request,ctx:AuthContext=Depends(require_context)):
    try:register=_uuid(register_id)
    except (ValueError,TypeError):raise HTTPException(422,'Invalid synthetic register') from None
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,False)
        try:rows,state,previous=_chain(conn,ctx,register)
        except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,'Invalid rehearsal history') from None
        return _reply({'synthetic_rehearsal':True,'label':LABEL,'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'register_id':register,'revision':len(rows),'state':state or CLOSED,'event_sha256':previous,'last_event':({**rows[-1]['payload'],'event_sha256':previous} if rows else None)})

@router.post('/{register_id}')
def commit(register_id:str,event:Event,request:Request,key:str=Header(alias='Idempotency-Key'),ctx:AuthContext=Depends(require_context)):
    try:
        register=_uuid(register_id);op=_uuid(event.operation_id)
        if key!=op or event.confirmed_rehearsal is not True or not 0<=event.expected_revision<MAX_EVENTS:raise ValueError
        command=checked_command(event.command)
    except (ValueError,TypeError,KeyError):raise HTTPException(422,'Invalid synthetic rehearsal operation') from None
    fingerprint=_hash([register,event.expected_revision,command,ctx.user_id])
    try:
        with request.app.state.db.connection() as conn:
            _auth(conn,ctx,request,True)
            rows,state,previous=_chain(conn,ctx,register)
            replay=conn.execute('SELECT register_id,actor_id,request_sha256,payload,event_sha256 FROM cash_lifecycle_rehearsal_events WHERE tenant_id=%s AND company_id=%s AND operation_id=%s',(*_scope(ctx),op)).fetchone()
            if replay:
                if str(replay['register_id'])!=register or str(replay['actor_id'])!=ctx.user_id or replay['request_sha256']!=fingerprint:raise ValueError
                return _reply({**replay['payload'],'event_sha256':replay['event_sha256']})
            if len(rows)!=event.expected_revision:raise ValueError
            shift=str(uuid4()) if command['kind']=='opening' else state['shift_id'] if state else None
            state,result=step(state,command,shift)
            payload={'synthetic_rehearsal':True,'label':LABEL,'tenant_id':ctx.tenant_id,'company_id':ctx.company_id,'register_id':register,'revision':len(rows)+1,'actor_id':ctx.user_id,'operation_id':op,'shift_id':shift,'kind':command['kind'],'command':command,'state':state,'result':result,'occurred_at':conn.execute('SELECT clock_timestamp() AS t').fetchone()['t'].isoformat(),'prev_sha256':previous}
            h=_hash(payload)
            conn.execute('INSERT INTO cash_lifecycle_rehearsal_events(tenant_id,company_id,register_id,revision,operation_id,actor_id,prev_sha256,event_sha256,request_sha256,payload) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(*_scope(ctx),register,len(rows)+1,op,ctx.user_id,previous,h,fingerprint,Jsonb(payload)))
            return _reply({**payload,'event_sha256':h})
    except (ValueError,TypeError,KeyError,AttributeError,UniqueViolation):raise HTTPException(409,'Rehearsal revision, operation or cash state conflict') from None
