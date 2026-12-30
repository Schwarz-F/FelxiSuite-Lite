"""Run approved portable rendering away from the REST and DB runtime process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore

_RENDER_SLOTS = BoundedSemaphore(2)
MAX_REQUEST = 2*1024*1024
MAX_PDF = 4*1024*1024

class RenderBusy(RuntimeError):pass
class RenderUnavailable(ValueError):pass


def render_bound_preview(data,resolved):
    return _render_request({"data":data,"resolved":resolved})

def render_bound_linked_invoice_preview(data,resolved):
    return _render_request({"data":data,"resolved":resolved,"linked_invoice_draft":True})


def render_bound_creditor_preview(data,resolved):
    return _render_request({"data":data,"resolved":resolved,"creditor_draft":True})


def render_bound_travel_preview(data,resolved):
    return _render_request({"data":data,"resolved":resolved,"travel_draft":True})

def render_bound_contract_preview(data,resolved):
    return _render_request({"data":data,"resolved":resolved,"contract_draft":True})

def render_bound_confirmation_candidate(data,resolved,number):
    """Internal candidate; no HTTP route exposes it."""
    return _render_request({"data":data,"resolved":resolved,"confirmation_number":number})

def render_bound_invoice_archive_candidate(data,resolved,number):
    return _render_request({"data":data,"resolved":resolved,"invoice_candidate_number":number})

def _render_request(request):
    payload=json.dumps(request,ensure_ascii=False,allow_nan=False).encode("utf-8")
    if len(payload)>MAX_REQUEST:raise RenderUnavailable("Layout request too large")
    if not _RENDER_SLOTS.acquire(blocking=False):raise RenderBusy("Renderer busy")
    try:
        with tempfile.TemporaryDirectory(prefix="sortware-render-") as temp:
            # Runtime import directories are provided by the trusted installation,
            # not by a document. Do not copy DSN, tokens or other ambient secrets.
            root=str(Path(__file__).resolve().parents[1])
            env={k:os.environ[k] for k in ("SYSTEMROOT","WINDIR","PATH","LANG","LC_ALL") if k in os.environ}
            paths=[root,*[p for p in sys.path if p and Path(p).is_absolute()]]
            env.update(PYTHONPATH=os.pathsep.join(dict.fromkeys(paths)),PYTHONNOUSERSITE="1",HOME=temp,USERPROFILE=temp,TEMP=temp,TMP=temp,TMPDIR=temp)
            try:
                result=subprocess.run([sys.executable,"-B","-m","server.design_render_worker"],
                        input=payload,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=20,
                        cwd=temp,env=env,check=False,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0) if os.name=="nt" else 0)
            except (OSError,subprocess.TimeoutExpired):raise RenderUnavailable("Renderer unavailable") from None
            if result.returncode or not 10<=len(result.stdout)<=MAX_PDF or not result.stdout.startswith(b"%PDF-"):
                raise RenderUnavailable("Preview not rendered")
            return result.stdout
    finally:_RENDER_SLOTS.release()
