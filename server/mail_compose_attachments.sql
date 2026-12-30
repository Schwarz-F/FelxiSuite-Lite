-- Actor-private current binary attachments to explicitly saved compose drafts.
-- No metadata or bytes in ordinary command ledger; separate immutable ID tombstones.
CREATE TABLE IF NOT EXISTS mail_compose_attachments (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 draft_id uuid NOT NULL, id uuid NOT NULL, filename text NOT NULL CHECK(length(filename) BETWEEN 1 AND 180 AND octet_length(filename)<=240),
 size integer NOT NULL CHECK(size BETWEEN 1 AND 2097152), sha256 char(64) NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 content bytea NOT NULL CHECK(octet_length(content)=size), attached_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,draft_id,id),
 FOREIGN KEY(tenant_id,company_id,actor_id,draft_id) REFERENCES mail_compose_drafts(tenant_id,company_id,actor_id,id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS mail_compose_attachment_ops (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL, operation_id uuid NOT NULL,
 draft_id uuid NOT NULL, attachment_id uuid NOT NULL, action text NOT NULL CHECK(action IN ('attach','remove')),
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id),
 UNIQUE(tenant_id,company_id,actor_id,draft_id,attachment_id,action),
 FOREIGN KEY(tenant_id,company_id,actor_id,operation_id) REFERENCES mail_compose_commands(tenant_id,company_id,actor_id,operation_id)
);
ALTER TABLE mail_compose_attachments ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_compose_attachments;
CREATE POLICY sortware_scope ON mail_compose_attachments FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
ALTER TABLE mail_compose_attachment_ops ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_compose_attachment_ops;
CREATE POLICY sortware_scope ON mail_compose_attachment_ops FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
DROP TRIGGER IF EXISTS immutable_compose_attachment ON mail_compose_attachments;
CREATE TRIGGER immutable_compose_attachment BEFORE UPDATE ON mail_compose_attachments FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_compose_attachment_op ON mail_compose_attachment_ops;
CREATE TRIGGER immutable_compose_attachment_op BEFORE UPDATE OR DELETE ON mail_compose_attachment_ops FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
-- A legacy whole-draft delete must not silently cascade hidden private files.
CREATE OR REPLACE FUNCTION reject_compose_draft_with_attachments() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM mail_compose_attachments a WHERE (a.tenant_id,a.company_id,a.actor_id,a.draft_id)=(OLD.tenant_id,OLD.company_id,OLD.actor_id,OLD.id)) THEN
  RAISE EXCEPTION 'Remove private attachments explicitly before deleting draft' USING ERRCODE='23514';
 END IF;
 RETURN OLD;
END; $$;
DROP TRIGGER IF EXISTS compose_draft_attachment_delete_guard ON mail_compose_drafts;
CREATE TRIGGER compose_draft_attachment_delete_guard BEFORE DELETE ON mail_compose_drafts FOR EACH ROW EXECUTE FUNCTION reject_compose_draft_with_attachments();
