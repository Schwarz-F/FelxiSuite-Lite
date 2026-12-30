-- Actor-private current unsent text drafts, separate from IMAP and outbound mail.
CREATE TABLE IF NOT EXISTS mail_compose_drafts (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 id uuid NOT NULL, sender_id uuid NOT NULL, sender_revision bigint NOT NULL CHECK(sender_revision>0),
 revision bigint NOT NULL CHECK(revision>0), data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND octet_length(data::text)<=200000),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,id),
 FOREIGN KEY(tenant_id,company_id,sender_id,sender_revision) REFERENCES server_sender_accounts(tenant_id,company_id,id,revision)
);
CREATE INDEX IF NOT EXISTS mail_compose_drafts_sender ON mail_compose_drafts(tenant_id,company_id,actor_id,sender_id,sender_revision,updated_at DESC);
CREATE TABLE IF NOT EXISTS mail_compose_commands (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, draft_id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>0), deleted boolean NOT NULL,
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE INDEX IF NOT EXISTS mail_compose_commands_draft ON mail_compose_commands(tenant_id,company_id,actor_id,draft_id);
ALTER TABLE mail_compose_drafts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_compose_drafts;
CREATE POLICY sortware_scope ON mail_compose_drafts FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
ALTER TABLE mail_compose_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_compose_commands;
CREATE POLICY sortware_scope ON mail_compose_commands FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
DROP TRIGGER IF EXISTS immutable_compose_command ON mail_compose_commands;
CREATE TRIGGER immutable_compose_command BEFORE UPDATE OR DELETE ON mail_compose_commands FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION check_mail_compose_revision() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.company_id IS DISTINCT FROM OLD.company_id OR NEW.actor_id IS DISTINCT FROM OLD.actor_id OR NEW.id IS DISTINCT FROM OLD.id OR NEW.sender_id IS DISTINCT FROM OLD.sender_id OR NEW.sender_revision IS DISTINCT FROM OLD.sender_revision OR NEW.revision<>OLD.revision+1 THEN
   RAISE EXCEPTION 'Invalid compose draft revision' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END; $$;
DROP TRIGGER IF EXISTS mail_compose_revision ON mail_compose_drafts;
CREATE TRIGGER mail_compose_revision BEFORE UPDATE ON mail_compose_drafts FOR EACH ROW EXECUTE FUNCTION check_mail_compose_revision();
