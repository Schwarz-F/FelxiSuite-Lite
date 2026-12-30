"""Pure strict data contract for a private *unsent* email draft."""
from email.headerregistry import Address
from email.errors import HeaderParseError
import unicodedata
from uuid import UUID

MAX_DRAFTS=20
MAX_RECIPIENTS=50
MAX_SUBJECT=500
MAX_BODY=30000
MAX_DRAFT_BYTES=150000
MAX_OPERATIONS=10000


def valid_uuid(value):
    try:return type(value) is str and str(UUID(value))==value and UUID(value).version==4
    except (ValueError,TypeError,AttributeError):return False


def clean_text(value,limit,*,multiline=False):
    if type(value) is not str or len(value)>limit:raise ValueError('Invalid draft text')
    allowed='\n\t' if multiline else ''
    if any((unicodedata.category(c).startswith('C') or c in '\u2028\u2029') and c not in allowed for c in value):raise ValueError('Invalid control character')
    return value


def address(value):
    value=clean_text(value,320)
    try:
        parsed=Address(addr_spec=value)
        if not value.isascii() or any(c.isspace() for c in value) or not parsed.username or not parsed.domain or parsed.addr_spec!=value:raise ValueError
    except (ValueError,HeaderParseError):raise ValueError('Exactly one plain address required') from None
    return value


def draft_data(value):
    if type(value) is not dict or set(value)!={'to','cc','bcc','subject','body'}:raise ValueError('Invalid private draft data')
    result={};recipients=set()
    for key in ('to','cc','bcc'):
        if type(value[key]) is not list or len(value[key])>MAX_RECIPIENTS:raise ValueError('Invalid recipient list')
        result[key]=[]
        for item in value[key]:
            item=address(item)
            if item.casefold() in recipients:raise ValueError('Duplicate recipient')
            recipients.add(item.casefold());result[key].append(item)
    if len(recipients)>MAX_RECIPIENTS:raise ValueError('Too many recipients')
    result['subject']=clean_text(value['subject'],MAX_SUBJECT)
    result['body']=clean_text(value['body'],MAX_BODY,multiline=True)
    if sum(len(s.encode('utf-8')) for s in [result['subject'],result['body'],*(v for k in ('to','cc','bcc') for v in result[k])])>MAX_DRAFT_BYTES:raise ValueError('Draft byte limit exceeded')
    return result
