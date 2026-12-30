"""Read-only explicit response proposal against selected central draft and opened INBOX."""
from core.travel_mail_response import proposal_request,proposal,digest,mail_projection
from services.server_mail_associations import MailAssociation,allowed as association_allowed
from services.server_client import ServerError

def allowed(client,session):
    return bool(association_allowed(client,session) and 'travel_mail_response_proposal' in client.features and 'travel_drafts' in client.features and ('*' in session.permissions or 'travel_drafts.read' in session.permissions))

class TravelMailResponse:
    def __init__(self,client,session,row,account,display):
        if not allowed(client,session):raise ServerError('Reiserückmeldung zur Prüfung nicht freigegeben.',403)
        self.client,self.session=client,session
        ref=MailAssociation(client,session,row,account);self.params=ref.params
        self.sender=row['account'];self.uid=row['uid'];self.path=ref.path.removesuffix('/association')+'/travel-response-proposal'
        self.scope={k:ref.expected[k] for k in ('tenant_id','company_id','actor_id')}
        projection=mail_projection(display)
        if (projection['uid'],projection['validity'])!=(self.uid,self.params['validity']):raise ValueError('Abweichender Nachrichtenbezug.')
        self.display_sha256=digest(projection)
    def prepare(self,target,classification):
        if not allowed(self.client,self.session):raise ServerError('Reiserückmeldung zur Prüfung nicht freigegeben.',403)
        cmd=proposal_request({**self.params,'display_sha256':self.display_sha256,'target':target,'classification':classification})
        from services.server_travel_drafts import TravelDraftsClient
        if target['kind']=='travel-drafts':
            record=TravelDraftsClient(self.client,self.session).read(target['id']);source=target
        else:
            from services.server_travel_contract_drafts import TravelContractDraftsClient
            record=TravelContractDraftsClient(self.client,self.session).read(target['id'])
            source={'kind':'travel-drafts',**record['data']['source_travel']}
        if record['revision']!=target['revision']:raise ServerError('Ausgewählter Reisevorgang wurde geändert.',412)
        value=self.client._request('POST',self.path,session=self.session,payload={'data':cmd})
        try:
            expected=proposal(self.scope,self.sender,self.uid,cmd,digest(record),source)
            if value!=expected:raise ValueError
            return value
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError('Reiserückmeldung nicht eindeutig geprüft.') from None
