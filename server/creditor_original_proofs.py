"""Source proof uploads for existing creditor draft revisions; opaque download only."""
from hashlib import sha256
import json,os,re,subprocess,sys,tempfile
from pathlib import Path
from threading import BoundedSemaphore
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request,Response
from fastapi.responses import JSONResponse
from server.auth import AuthContext,require_context
from server.resources import _scope,lock_scope
from server.creditor_invoice_drafts import _auth,_get,_dto
from server.attachments import DraftAttachmentInput,_payload,_filename,_disposition,MAX_DRAFT_BYTES,MAX_DRAFT_FILES,MAX_COMPANY_BYTES

router=APIRouter(prefix="/api/v1/creditor-invoice-drafts",tags=["creditor original proof"])
SLOTS=BoundedSemaphore(2)


def _revision(if_match):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match) or int(if_match[1:-1])>=2**63:raise HTTPException(400,"Invalid revision")
    return int(if_match[1:-1])


def _current(conn,ctx,ident,revision):
    row=_get(conn,ctx,ident)
    if row is None:raise HTTPException(404,"Creditor draft unavailable")
    if row["revision"]!=revision:raise HTTPException(412,"Creditor draft revision changed")
    _dto(ctx,row)
    return row


def _metadata(row):
    return {"id":str(row["id"]),"draft_revision":row["draft_revision"],"filename":row["filename"],"size":row["size"],"sha256":str(row["sha256"]).strip(),"attached_at":row["attached_at"].isoformat()}


def _response(ctx,draft,revision,row):
    return JSONResponse({"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"id":str(row["id"]),"draft_id":str(draft),"revision":revision,"attachment":_metadata(row)},headers={"Cache-Control":"no-store"})


def _validate_pdf(content):
    if not SLOTS.acquire(blocking=False):raise HTTPException(503,"Original PDF parser busy")
    try:
        with tempfile.TemporaryDirectory(prefix="sortware-original-proof-") as temp:
            root=str(Path(__file__).resolve().parents[1])
            env={k:os.environ[k] for k in ("SYSTEMROOT","WINDIR","PATH","LANG","LC_ALL") if k in os.environ}
            paths=[root,*[p for p in sys.path if p and Path(p).is_absolute()]]
            env.update(PYTHONPATH=os.pathsep.join(dict.fromkeys(paths)),PYTHONNOUSERSITE="1",HOME=temp,USERPROFILE=temp,TEMP=temp,TMP=temp,TMPDIR=temp)
            try:
                result=subprocess.run([sys.executable,"-B","-m","server.creditor_original_pdf_worker"],input=content,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=7,cwd=temp,env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            except (subprocess.TimeoutExpired,OSError):raise HTTPException(503,"Original PDF parser unavailable") from None
            if result.returncode!=0 or result.stdout!=b"OK":raise HTTPException(422,"Only passive, unencrypted, complete original PDFs accepted")
    finally:SLOTS.release()


@router.get("/{ident}/originals")
def list_proofs(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match)
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request);_current(conn,ctx,ident,revision)
        rows=conn.execute("""SELECT id,draft_revision,filename,size,sha256,attached_at FROM creditor_invoice_original_proofs
          WHERE tenant_id=%s AND company_id=%s AND draft_id=%s AND draft_revision<=%s ORDER BY attached_at,id LIMIT 21""",(*_scope(ctx),ident,revision)).fetchall()
        if len(rows)>20:raise HTTPException(409,"Original proof quota exceeded")
        return JSONResponse({"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"draft_id":str(ident),"revision":revision,"items":[_metadata(r) for r in rows]},headers={"Cache-Control":"no-store"})


def _prior(conn,ctx,ident,revision,operation,digest):
    row=conn.execute("SELECT id,draft_id,draft_revision,filename,size,sha256,attached_at,actor_id,request_sha256 FROM creditor_invoice_original_proofs WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
    if row:
        if str(row["actor_id"])!=str(ctx.user_id) or row["draft_id"]!=ident or row["draft_revision"]!=revision or str(row["request_sha256"]).strip()!=digest:raise HTTPException(409,"Original proof operation conflict")
        return _response(ctx,ident,revision,row)
    return None


@router.post("/{ident}/originals")
def upload_proof(ident:UUID,payload:DraftAttachmentInput,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match)
    try:
        operation=UUID(idempotency_key or "")
        if operation.version!=4:raise ValueError
        proof,name,content,digest=_payload(payload);proof=UUID(proof)
        if proof.version!=4 or not name.lower().endswith(".pdf"):raise ValueError
    except (ValueError,TypeError):raise HTTPException(422,"Original PDF and UUIDv4 identifiers required") from None
    fingerprint=sha256(json.dumps([str(ident),revision,str(proof),name,digest,len(content)],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    # Check authorization/current revision before expensive parsing; exact
    # idempotent retries remain valid even if the draft advanced.
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True)
        prior=_prior(conn,ctx,ident,revision,operation,fingerprint)
        if prior:return prior
        _current(conn,ctx,ident,revision)
    _validate_pdf(content)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=_prior(conn,ctx,ident,revision,operation,fingerprint)
        if prior:return prior
        _current(conn,ctx,ident,revision)
        if conn.execute("SELECT 1 FROM creditor_invoice_original_proofs WHERE tenant_id=%s AND company_id=%s AND (id=%s OR (draft_id=%s AND draft_revision=%s AND sha256=%s))",(*_scope(ctx),proof,ident,revision,digest)).fetchone():raise HTTPException(409,"Original proof already exists")
        usage=conn.execute("SELECT count(*) AS files,coalesce(sum(size),0) AS bytes FROM creditor_invoice_original_proofs WHERE tenant_id=%s AND company_id=%s AND draft_id=%s",(*_scope(ctx),ident)).fetchone()
        company=conn.execute("SELECT coalesce(sum(size),0) AS bytes FROM creditor_invoice_original_proofs WHERE tenant_id=%s AND company_id=%s",_scope(ctx)).fetchone()
        if usage["files"]>=MAX_DRAFT_FILES or usage["bytes"]+len(content)>MAX_DRAFT_BYTES or company["bytes"]+len(content)>MAX_COMPANY_BYTES:raise HTTPException(409,"Original proof quota reached")
        row=conn.execute("""INSERT INTO creditor_invoice_original_proofs(tenant_id,company_id,draft_id,draft_revision,id,operation_id,actor_id,request_sha256,filename,sha256,size,content)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,draft_revision,filename,size,sha256,attached_at""",
          (*_scope(ctx),ident,revision,proof,operation,ctx.user_id,fingerprint,name,digest,len(content),content)).fetchone()
        return _response(ctx,ident,revision,row)


@router.get("/{ident}/originals/{proof}",response_class=Response)
def download_proof(ident:UUID,proof:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match)
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request);_current(conn,ctx,ident,revision)
        row=conn.execute("SELECT * FROM creditor_invoice_original_proofs WHERE tenant_id=%s AND company_id=%s AND draft_id=%s AND id=%s AND draft_revision<=%s",(*_scope(ctx),ident,proof,revision)).fetchone()
        if not row:raise HTTPException(404,"Original proof unavailable")
        content=bytes(row["content"]);digest=str(row["sha256"]).strip()
        if len(content)!=row["size"] or sha256(content).hexdigest()!=digest or not content.startswith(b"%PDF-"):raise HTTPException(503,"Original proof integrity failure")
        return Response(content,media_type="application/octet-stream",headers={"Content-Disposition":_disposition(_filename(row["filename"])),"X-Content-Type-Options":"nosniff","Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; sandbox","X-Attachment-SHA256":digest,"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,"X-Draft-Id":str(ident),"X-Proof-Id":str(proof),"X-Proof-Revision":str(row["draft_revision"]),"ETag":f'"{revision}"'})
