"""Strict client of private explicitly selected central compose-draft attachments."""
from base64 import b64encode
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from core.mail_compose_draft import valid_uuid
from services.server_compose_drafts import ComposeDrafts,allowed as draft_allowed
from services.server_client import ServerError,PreparedAttachment,prepare_attachment,attachment_basename

MAX_FILE=2*1024*1024
MAX_FILES=10
MAX_DRAFT_BYTES=10*1024*1024


def allowed(client,session,*,write=False):
    return bool(draft_allowed(client,session,write=write) and 'central_compose_attachments' in client.features and ('*' in session.permissions or ('mail_compose_attachment.write' if write else 'mail_compose_attachment.read') in session.permissions))


def prepare_compose_attachment(path):
    # The caller must pass the explicitly selected regular file, never a
    # server-supplied path. Existing reader fences lstat/fstat/change/symlinks.
    try:
        if not 1<=Path(path).lstat().st_size<=MAX_FILE:raise ServerError('Datei darf maximal 2 MiB groß sein.')
    except OSError:raise ServerError('Gewählte Datei nicht lesbar.') from None
    result=prepare_attachment(path)
    if result.size>MAX_FILE:raise ServerError('Datei darf maximal 2 MiB groß sein.')
    return result


class ComposeAttachments:
    def __init__(self,client,session,account):
        if not allowed(client,session):raise ServerError('Private zentrale Mailanlagen nicht verfügbar.',403)
        self.drafts=ComposeDrafts(client,session,account);self.client,self.session=client,session
        self.expected=self.drafts.expected;self.params=self.drafts.params;self.path=self.drafts.path

    def _access(self,*,write=False):
        if not allowed(self.client,self.session,write=write):raise ServerError('Private zentrale Mailanlagen nicht verfügbar.',403)

    def _path(self,ident,revision):
        if not valid_uuid(ident) or type(revision) is not int or not 1<=revision<2**63:raise ValueError('Ungültiger Mailentwurf')
        return self.path+'/'+ident+'/attachments'

    def _metadata(self,row):
        if type(row) is not dict or set(row)!={'id','filename','size','sha256','attached_at'} or not valid_uuid(row['id']):raise ValueError('Invalid attachment metadata')
        meta=self.client._attachment_meta(row)
        if meta!=row or not 1<=row['size']<=MAX_FILE or datetime.fromisoformat(row['attached_at']).tzinfo is None:raise ValueError('Invalid private attachment metadata')
        return row

    def list(self,ident,revision):
        self._access();path=self._path(ident,revision)
        result=self.client._request('GET',path,session=self.session,params={**self.params,'revision':revision})
        try:
            self.drafts._checked(result,{'id','revision','items'})
            if result['id']!=ident or type(result['revision']) is not int or result['revision']!=revision or type(result['items']) is not list or len(result['items'])>MAX_FILES:raise ValueError
            items=[self._metadata(row) for row in result['items']]
            if len({r['id'] for r in items})!=len(items) or sum(r['size'] for r in items)>MAX_DRAFT_BYTES:raise ValueError
            return items
        except (ValueError,TypeError,KeyError,AttributeError,ServerError):raise ServerError('Private Mailanlagen nicht eindeutig bestätigt.') from None

    def download(self,ident,revision,metadata):
        self._access();path=self._path(ident,revision);meta=self._metadata(metadata)
        result=self.client._request('GET',path+'/'+meta['id'],session=self.session,params={**self.params,'revision':revision},binary=True)
        if type(result) is not tuple or len(result)!=3:raise ServerError('Dateiantwort ungültig.')
        data,digest,mimetype=result
        if type(data) is not bytes or type(mimetype) is not str or mimetype.split(';',1)[0].strip().lower()!='application/octet-stream' or len(data)!=meta['size'] or digest!=meta['sha256'] or sha256(data).hexdigest()!=meta['sha256']:raise ServerError('Datei-Prüfsumme oder Größe stimmt nicht. Nichts gespeichert.')
        return data

    def attach(self,ident,revision,prepared):
        self._access(write=True)
        if not isinstance(prepared,PreparedAttachment) or not valid_uuid(prepared.id) or not valid_uuid(prepared.key) or type(prepared.content) is not bytes or not 1<=len(prepared.content)<=MAX_FILE or prepared.size!=len(prepared.content) or sha256(prepared.content).hexdigest()!=prepared.digest or attachment_basename(prepared.filename)!=prepared.filename:raise ValueError('Gewählte Dateianlage ist nicht unverändert und eindeutig.')
        payload={'id':prepared.id,'filename':prepared.filename,'size':prepared.size,'sha256':prepared.digest,'content_base64':b64encode(prepared.content).decode('ascii')}
        return self._mutate(ident,revision,prepared.id,prepared.key,payload=payload)

    def remove(self,ident,revision,attachment,operation,*,confirmed=False):
        self._access(write=True)
        if confirmed is not True:raise ValueError('Entfernung ausdrücklich bestätigen')
        return self._mutate(ident,revision,attachment,operation,remove=True)

    def _mutate(self,ident,revision,attachment,operation,*,payload=None,remove=False):
        path=self._path(ident,revision)
        if not valid_uuid(attachment) or not valid_uuid(operation) or revision>=2**63-1:raise ValueError('Ungültige private Anlagenoperation')
        try:
            response=self.client._request('DELETE' if remove else 'POST',path+'/'+attachment if remove else path,session=self.session,params=self.params,payload=payload,headers={'If-Match':f'"{revision}"','Idempotency-Key':operation})
        except ServerError as exc:
            if exc.uncertain or exc.status is None or exc.status>=500:raise ServerError('Private Anlagenänderung nicht eindeutig bestätigt. Erneut abrufen.',exc.status,uncertain=True) from None
            raise
        try:
            receipt=self.drafts._checked(response,{'id','revision','attachment_id','action'})
            if receipt['id']!=ident or receipt['attachment_id']!=attachment or type(receipt['revision']) is not int or receipt['revision']!=revision+1 or receipt['action']!=('remove' if remove else 'attach'):raise ValueError
            return {k:receipt[k] for k in ('id','revision','attachment_id','action')}
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Private Anlagenänderung nicht eindeutig bestätigt. Erneut abrufen.',uncertain=True) from None
