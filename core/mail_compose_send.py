"""Pure explicit compose-send intent and SMTP-worker-compatible passive MIME."""
from datetime import datetime,timezone
from email import policy
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime
from hashlib import sha256
import hmac,json,re,secrets,time
from core.mail_compose_draft import address,clean_text,draft_data,valid_uuid

CONFIRM_SECONDS=120
STATES=('accepted','not_sent','unknown')
DIGEST=re.compile(r'[0-9a-f]{64}\Z')
TOKEN=re.compile(r'([0-9]{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})\Z')


def exact_address(value):
    value=address(value)
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+",value):raise ValueError('Unsupported single SMTP address')
    return value


def send_intent(scope,ident,revision,from_address,from_label,data,*,allow_multi=False):
    if type(scope) is not dict or set(scope)!={'tenant_id','company_id','actor_id','sender_id','sender_revision'} or any(type(scope[k]) is not str for k in ('tenant_id','company_id','actor_id','sender_id')) or type(scope['sender_revision']) is not int or not 1<=scope['sender_revision']<2**63 or not valid_uuid(ident) or type(revision) is not int or not 1<=revision<2**63:raise ValueError('Invalid draft send identity')
    data=draft_data(data)
    if allow_multi:
        if not any(data[k] for k in ('to','cc','bcc')):raise ValueError('At least one explicit recipient required')
    elif len(data['to'])!=1 or data['cc'] or data['bcc']:raise ValueError('Exactly one To address, no Cc/Bcc in this send pilot')
    for key in ('to','cc','bcc'):
        for recipient in data[key]:exact_address(recipient)
    exact_address(from_address)
    if not data['subject'].strip() or not clean_text(from_label,120).strip():raise ValueError('Subject and sender label required')
    return {**scope,'id':ident,'revision':revision,'from_address':from_address,'from_label':from_label,'data':data}


def intent_sha(intent):
    checked=send_intent({k:intent[k] for k in ('tenant_id','company_id','actor_id','sender_id','sender_revision')},intent['id'],intent['revision'],intent['from_address'],intent['from_label'],intent['data'],allow_multi=True)
    if checked!=intent:raise ValueError('Invalid send intent')
    return sha256(json.dumps(intent,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def proof(secret,digest,*,now=None):
    if type(secret) is not bytes or len(secret)<32 or type(digest) is not str or not DIGEST.fullmatch(digest):raise ValueError('Invalid confirmation proof inputs')
    now=int(time.time()) if now is None else now
    head=f'{now+CONFIRM_SECONDS}.{secrets.token_hex(16)}'
    signature=hmac.new(secret,(digest+'.'+head).encode('ascii'),'sha256').hexdigest()
    return head+'.'+signature


def proof_valid(secret,digest,token,*,now=None):
    if type(secret) is not bytes or len(secret)<32 or type(digest) is not str or not DIGEST.fullmatch(digest) or type(token) is not str:return False
    match=TOKEN.fullmatch(token)
    if not match:return False
    expires,nonce,signature=match.groups();now=int(time.time()) if now is None else now
    if not 0<int(expires)-now<=CONFIRM_SECONDS:return False
    expected=hmac.new(secret,(digest+'.'+expires+'.'+nonce).encode('ascii'),'sha256').hexdigest()
    return hmac.compare_digest(signature,expected)


def mime(intent,operation):
    intent_sha(intent)
    if not valid_uuid(operation):raise ValueError('Invalid send operation')
    message_id='<sortware.'+operation.replace('-','')+'@felxisuite.invalid>'
    msg=EmailMessage(policy=policy.SMTP)
    msg['From']=Address(display_name=intent['from_label'],addr_spec=intent['from_address'])
    if intent['data']['to']:msg['To']=tuple(Address(addr_spec=addr) for addr in intent['data']['to'])
    if intent['data']['cc']:msg['Cc']=tuple(Address(addr_spec=addr) for addr in intent['data']['cc'])
    # Bcc stays exclusively in the separately confirmed SMTP RCPT envelope.
    msg['Subject']=intent['data']['subject']
    msg['Date']=format_datetime(datetime.now(timezone.utc));msg['Message-ID']=message_id
    msg.set_content(intent['data']['body'],cte='quoted-printable')
    # Existing verified server SMTP worker accepts multipart/mixed only.
    # A legitimate multipart envelope with exactly one text/plain part has
    # no fake attachment and needs no relaxation of worker validation.
    msg.make_mixed();raw=msg.as_bytes()
    if not 1<=len(raw)<=6*1024*1024:raise ValueError('Mail too large')
    return raw,message_id


# A bounded, deliberately non-transport rehearsal for private draft files.
# The current SMTP worker rejects multiple MIME parts. Never route this
# message through the existing text send protocol.
ATTACHMENT_MAX_BYTES=2*1024*1024
ATTACHMENT_MAX_FILES=10
ATTACHMENT_MIME_LIMIT=6*1024*1024


def attachment_rehearsal(intent, rows, selected, operation):
    """Verify ALL stored files and explicit selected IDs; no provider call.

    Return only passive bytes and exact scope-bound manifest/digest to caller.
    Raw data must remain in process memory, never logs or persistence.
    """
    from email.parser import BytesParser
    import unicodedata
    intent_sha(intent)
    if type(rows) is not list or type(selected) is not list or not 1<=len(rows)<=ATTACHMENT_MAX_FILES or len(rows)!=len(selected) or any(not valid_uuid(x) for x in selected) or len(set(selected))!=len(selected):raise ValueError('Exact full attachment selection required')
    by_id={}; total=0
    for row in rows:
        if type(row) is not dict or set(row)!={'id','filename','size','sha256','content'}:raise ValueError('Invalid attachment row')
        ident=row['id'];name=row['filename'];size=row['size'];digest=row['sha256'];content=row['content']
        if not valid_uuid(ident) or ident in by_id or type(content) is not bytes or type(size) is not int or not 1<=size<=ATTACHMENT_MAX_BYTES or len(content)!=size or type(digest) is not str or not DIGEST.fullmatch(digest) or sha256(content).hexdigest()!=digest:raise ValueError('Attachment integrity mismatch')
        if type(name) is not str or name!=unicodedata.normalize('NFC',name) or not name or name!=name.strip() or name.startswith('.') or name.endswith('.') or len(name)>180 or any(unicodedata.category(c).startswith('C') or c in '<>:"/\\|?*' for c in name) or re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])',name.split('.',1)[0].rstrip()) or len(name.encode('utf-8'))>240:raise ValueError('Invalid attachment filename')
        by_id[ident]=row;total+=size
    if set(by_id)!=set(selected) or total>10*1024*1024:raise ValueError('Attachment selection or quota changed')
    # Reject clearly impossible messages before allocating encoded content.
    if sum(4*((row['size']+2)//3) for row in rows)>ATTACHMENT_MIME_LIMIT:raise ValueError('Attachment message too large')
    manifest=[{k:by_id[i][k] for k in ('id','filename','size','sha256')} for i in selected]
    digest=attachment_intent_sha(intent,manifest)
    raw,message_id=mime(intent,operation)
    msg=BytesParser(policy=policy.SMTP).parsebytes(raw)
    for ident in selected:
        row=by_id[ident]
        msg.add_attachment(row['content'],maintype='application',subtype='octet-stream',filename=row['filename'],cte='base64')
    raw=msg.as_bytes(policy=policy.SMTP)
    if not 1<=len(raw)<=ATTACHMENT_MIME_LIMIT:raise ValueError('Attachment message too large')
    return raw,message_id,manifest,digest


def attachment_intent_sha(intent,manifest):
    intent_sha(intent)
    if type(manifest) is not list or not 1<=len(manifest)<=ATTACHMENT_MAX_FILES:raise ValueError('Invalid attachment manifest')
    seen=set()
    for row in manifest:
        if type(row) is not dict or set(row)!={'id','filename','size','sha256'} or not valid_uuid(row['id']) or row['id'] in seen or type(row['filename']) is not str or type(row['size']) is not int or not 1<=row['size']<=ATTACHMENT_MAX_BYTES or type(row['sha256']) is not str or not DIGEST.fullmatch(row['sha256']):raise ValueError('Invalid attachment manifest')
        seen.add(row['id'])
    return sha256(json.dumps({'purpose':'private-compose-attachment-rehearsal-v1','intent':intent,'attachments':manifest},sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def attachment_dispatch_intent_sha(intent,manifest):
    return sha256(('private-attachment-dispatch-v1:'+attachment_intent_sha(intent,manifest)).encode('ascii')).hexdigest()
