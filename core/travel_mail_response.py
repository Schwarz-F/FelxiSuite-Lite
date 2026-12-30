"""Pure, read-only travel response proposal. Never infer acceptance from mail text."""
from datetime import datetime
from hashlib import sha256
from uuid import UUID
import json,re
UINT=2**32-1
CLASSIFICATIONS=('customer_message','clarification_needed','possible_acceptance')
KINDS=('travel-drafts','travel-contract-drafts')
NO_EFFECT={'proposal_only':True,'persisted':False,'acceptance_confirmed':False,'binding_effect':False,'booking_effect':False,'financial_effect':False,'mail_sent':False}
REQUIRED_CHECKS=('sender_identity','exact_offer_and_version','customer_intent','complete_terms','manual_review')

def ident(v):
    if type(v) is not str or str(UUID(v))!=v or not UUID(v).int:raise ValueError('Invalid identity')
    return v

def revision(v):
    if type(v) is not int or not 1<=v<2**63:raise ValueError('Invalid revision')
    return v

def uint(v):
    if type(v) is not int or not 1<=v<=UINT:raise ValueError('Invalid mail identity')
    return v

def digest(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def hex_digest(v):
    if type(v) is not str or not re.fullmatch('[0-9a-f]{64}',v):raise ValueError('Invalid hash')
    return v

def target_ref(target):
    if type(target) is not dict or set(target)!={'kind','id','revision'} or target['kind'] not in KINDS:raise ValueError('Invalid travel target')
    return {'kind':target['kind'],'id':ident(target['id']),'revision':revision(target['revision'])}

def mail_projection(message):
    # Only content displayed by the verified server client. Attachments are named,
    # never read, fetched or interpreted. This is not a raw MIME evidence hash.
    if type(message) is not dict:raise ValueError('Invalid message')
    projected={k:message[k] for k in ('uid','validity','subject','from','to','date','body','attachments')}
    uint(projected['uid']);uint(projected['validity'])
    if type(projected['date']) is not str or len(projected['date'])>64 or datetime.fromisoformat(projected['date']).utcoffset() is None:raise ValueError('Invalid timestamp')
    for k,n in (('subject',500),('from',500),('to',500),('body',100000)):
        if type(projected[k]) is not str or len(projected[k])>n:raise ValueError('Invalid message text')
    items=projected['attachments']
    if type(items) is not list or len(items)>30 or any(type(v) is not str or len(v)>240 for v in items):raise ValueError('Invalid attachment names')
    return projected

def proposal_request(value):
    keys={'folder','sender_revision','validity','display_sha256','target','classification'}
    if type(value) is not dict or set(value)!=keys or value['folder']!='INBOX' or value['classification'] not in CLASSIFICATIONS:raise ValueError('Invalid response proposal')
    return {'folder':'INBOX','sender_revision':revision(value['sender_revision']),'validity':uint(value['validity']),'display_sha256':hex_digest(value['display_sha256']),'target':target_ref(value['target']),'classification':value['classification']}

def proposal(scope,sender_id,uid,command,target_sha256,source):
    command=proposal_request(command);source=target_ref(source)
    if source['kind']!='travel-drafts':raise ValueError('Invalid source planning')
    if command['target']['kind']=='travel-drafts' and command['target']!=source:raise ValueError('Wrong source planning')
    if type(scope) is not dict or set(scope)!={'tenant_id','company_id','actor_id'}:raise ValueError('Invalid scope')
    for v in scope.values():ident(v)
    data={**scope,'sender_id':ident(sender_id),'uid':uint(uid),**command,'target_sha256':hex_digest(target_sha256),'source_travel':source,**NO_EFFECT,'required_checks':list(REQUIRED_CHECKS)}
    return {**data,'proposal_sha256':digest(data)}
