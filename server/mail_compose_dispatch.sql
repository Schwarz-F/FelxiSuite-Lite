-- Actor-private send reservation/result only; no recipient, subject, body, MIME or secrets.
CREATE TABLE IF NOT EXISTS mail_compose_send_attempts (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, draft_id uuid NOT NULL, draft_revision bigint NOT NULL CHECK(draft_revision>0),
 sender_id uuid NOT NULL, sender_revision bigint NOT NULL CHECK(sender_revision>0),
 intent_sha256 char(64) NOT NULL CHECK(intent_sha256 ~ '^[0-9a-f]{64}$'),
 confirmation_sha256 char(64) NOT NULL CHECK(confirmation_sha256 ~ '^[0-9a-f]{64}$'),
 mime_sha256 char(64) NOT NULL CHECK(mime_sha256 ~ '^[0-9a-f]{64}$'),
 message_id text NOT NULL CHECK(length(message_id)<=128),created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id),
 UNIQUE(tenant_id,company_id,actor_id,confirmation_sha256),
 FOREIGN KEY(tenant_id,company_id,sender_id,sender_revision) REFERENCES server_sender_accounts(tenant_id,company_id,id,revision)
);
CREATE INDEX IF NOT EXISTS mail_compose_send_draft ON mail_compose_send_attempts(tenant_id,company_id,actor_id,draft_id);
CREATE INDEX IF NOT EXISTS mail_compose_send_rate ON mail_compose_send_attempts(tenant_id,company_id,actor_id,created_at);
CREATE TABLE IF NOT EXISTS mail_compose_send_results (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL, operation_id uuid NOT NULL,
 state text NOT NULL CHECK(state IN ('accepted','not_sent','unknown')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,actor_id,operation_id) REFERENCES mail_compose_send_attempts(tenant_id,company_id,actor_id,operation_id)
);
ALTER TABLE mail_compose_send_attempts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_compose_send_attempts;
CREATE POLICY sortware_scope ON mail_compose_send_attempts FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
ALTER TABLE mail_compose_send_results ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_compose_send_results;
CREATE POLICY sortware_scope ON mail_compose_send_results FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
DROP TRIGGER IF EXISTS immutable_compose_send_attempt ON mail_compose_send_attempts;
CREATE TRIGGER immutable_compose_send_attempt BEFORE UPDATE OR DELETE ON mail_compose_send_attempts FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_compose_send_result ON mail_compose_send_results;
CREATE TRIGGER immutable_compose_send_result BEFORE UPDATE OR DELETE ON mail_compose_send_results FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
