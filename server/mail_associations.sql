-- Private actor-level link metadata only; no mail contents, file paths or URLs.
CREATE TABLE IF NOT EXISTS mail_association_versions (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 sender_id uuid NOT NULL, sender_revision bigint NOT NULL CHECK(sender_revision>0),
 folder text NOT NULL CHECK(folder='INBOX'), validity bigint NOT NULL CHECK(validity BETWEEN 1 AND 4294967295),
 uid bigint NOT NULL CHECK(uid BETWEEN 1 AND 4294967295), revision bigint NOT NULL CHECK(revision>0),
 target_kind text CHECK(target_kind IN ('customers','order-drafts','confirmed-orders')),
 target_id uuid, target_revision bigint CHECK(target_revision>0),
 operation_id uuid NOT NULL, request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,sender_id,sender_revision,folder,validity,uid,revision),
 UNIQUE(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,sender_id,sender_revision) REFERENCES server_sender_accounts(tenant_id,company_id,id,revision),
 CHECK((target_kind IS NULL AND target_id IS NULL AND target_revision IS NULL) OR
       (target_kind IS NOT NULL AND target_id IS NOT NULL AND target_revision IS NOT NULL))
);
ALTER TABLE mail_association_versions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_association_versions;
CREATE POLICY sortware_scope ON mail_association_versions FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND actor_id::text=current_setting('sortware.mail_draft_actor',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
DROP TRIGGER IF EXISTS immutable_mail_association ON mail_association_versions;
CREATE TRIGGER immutable_mail_association BEFORE UPDATE OR DELETE ON mail_association_versions
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
