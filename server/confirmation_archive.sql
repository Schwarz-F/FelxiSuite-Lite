-- Internal closed preparation stage. No runtime read/write grants or HTTP route.
-- Exact allocation and design version references are tied to the same company.
CREATE UNIQUE INDEX IF NOT EXISTS document_number_archive_fk
 ON document_number_allocations(tenant_id,company_id,record_id,operation_id,number);
CREATE TABLE IF NOT EXISTS confirmation_archive(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 operation_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 draft_revision bigint NOT NULL CHECK(draft_revision>=1),
 number text NOT NULL,
 code text NOT NULL DEFAULT 'confirmation' CHECK(code='confirmation'),
 binding_revision bigint NOT NULL CHECK(binding_revision>=1),
 template_sha256 char(64) NOT NULL CHECK(template_sha256 ~ '^[0-9a-f]{64}$'),
 output_sha256 char(64) NOT NULL CHECK(output_sha256 ~ '^[0-9a-f]{64}$'),
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
 snapshot_sha256 char(64) NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 pdf bytea NOT NULL CHECK(octet_length(pdf) BETWEEN 10 AND 4194304 AND substring(pdf from 1 for 5)=decode('255044462d','hex')),
 pdf_sha256 char(64) NOT NULL CHECK(pdf_sha256 ~ '^[0-9a-f]{64}$'),
 archived_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,id) REFERENCES followup_drafts(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,id,operation_id,number)
   REFERENCES document_number_allocations(tenant_id,company_id,record_id,operation_id,number),
 FOREIGN KEY(tenant_id,company_id,code,binding_revision)
   REFERENCES document_type_design_versions(tenant_id,company_id,code,revision)
);
ALTER TABLE confirmation_archive ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON confirmation_archive;
CREATE POLICY sortware_scope ON confirmation_archive FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
DROP TRIGGER IF EXISTS immutable_confirmation_archive ON confirmation_archive;
CREATE TRIGGER immutable_confirmation_archive BEFORE UPDATE OR DELETE ON confirmation_archive
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();

-- Number allocations are visible to the existing order runtime without granting
-- access to private PDFs. They establish the boundary for draft edits.
-- Serialize detail changes with the archive inside the same company scope.
CREATE OR REPLACE FUNCTION guard_numbered_followup_details() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Cannot delete follow-up details' USING ERRCODE='23514'; END IF;
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM document_number_allocations WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND record_id=NEW.id) THEN
  RAISE EXCEPTION 'Numbered follow-up details are immutable' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS guard_numbered_followup_details ON followup_draft_details;
CREATE TRIGGER guard_numbered_followup_details BEFORE INSERT OR UPDATE OR DELETE ON followup_draft_details
 FOR EACH ROW EXECUTE FUNCTION guard_numbered_followup_details();


-- Private preparation only: no dispatch state, provider, credentials or outbox.
-- Attachment is the existing immutable archive, never a second PDF copy.
CREATE TABLE IF NOT EXISTS confirmation_mail_drafts(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, archive_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 revision bigint NOT NULL CHECK(revision>=1),
 recipient text NOT NULL CHECK(length(recipient)<=320),
 subject text NOT NULL CHECK(length(subject)<=240),
 body text NOT NULL CHECK(length(body)<=20000),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,archive_id,actor_id),
 FOREIGN KEY(tenant_id,company_id,archive_id) REFERENCES confirmation_archive(tenant_id,company_id,id)
);
ALTER TABLE confirmation_mail_drafts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON confirmation_mail_drafts;
CREATE POLICY sortware_scope ON confirmation_mail_drafts FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND actor_id::text=current_setting('sortware.mail_draft_actor',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND actor_id::text=current_setting('sortware.mail_draft_actor',true));


-- Explicit sender identity registry: metadata only, not provider authorization.
-- Immutable revisions prevent historical draft bindings from drifting.
CREATE TABLE IF NOT EXISTS server_sender_accounts(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>=1), owner_id uuid NOT NULL REFERENCES server_users(id),
 scope text NOT NULL CHECK(scope IN ('personal','company')),
 label text NOT NULL CHECK(length(label) BETWEEN 1 AND 120),
 address text NOT NULL CHECK(length(address) BETWEEN 3 AND 320),
 active boolean NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id,revision),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE INDEX IF NOT EXISTS server_sender_scope_revision ON server_sender_accounts(tenant_id,company_id,id,revision DESC);
ALTER TABLE server_sender_accounts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON server_sender_accounts;
CREATE POLICY sortware_scope ON server_sender_accounts FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND (scope='company' OR owner_id::text=current_setting('sortware.mail_draft_actor',true)))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND (scope='company' OR owner_id::text=current_setting('sortware.mail_draft_actor',true)));
DROP TRIGGER IF EXISTS immutable_sender_account ON server_sender_accounts;
CREATE TRIGGER immutable_sender_account BEFORE UPDATE OR DELETE ON server_sender_accounts
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
ALTER TABLE confirmation_mail_drafts ADD COLUMN IF NOT EXISTS sender_id uuid;
ALTER TABLE confirmation_mail_drafts ADD COLUMN IF NOT EXISTS sender_revision bigint;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='confirmation_mail_drafts'::regclass AND conname='confirmation_mail_sender_pair') THEN
   ALTER TABLE confirmation_mail_drafts ADD CONSTRAINT confirmation_mail_sender_pair CHECK((sender_id IS NULL)=(sender_revision IS NULL));
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='confirmation_mail_drafts'::regclass AND conname='confirmation_mail_sender_fk') THEN
   ALTER TABLE confirmation_mail_drafts ADD CONSTRAINT confirmation_mail_sender_fk FOREIGN KEY(tenant_id,company_id,sender_id,sender_revision) REFERENCES server_sender_accounts(tenant_id,company_id,id,revision);
 END IF;
END $$;


-- Preserve identity/visibility and chronological revisions also below HTTP.
CREATE OR REPLACE FUNCTION guard_sender_account_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous server_sender_accounts%ROWTYPE;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO previous FROM server_sender_accounts
 WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.id
 ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
  IF NEW.revision<>previous.revision+1 OR NEW.owner_id<>previous.owner_id OR NEW.scope<>previous.scope THEN
   RAISE EXCEPTION 'Invalid sender identity revision or scope' USING ERRCODE='23514';
  END IF;
 ELSE
  IF NEW.revision<>1 OR NEW.owner_id::text IS DISTINCT FROM current_setting('sortware.mail_draft_actor',true) THEN
   RAISE EXCEPTION 'Invalid initial sender identity' USING ERRCODE='23514';
  END IF;
 END IF;
 -- Protect a stale repeatable-read writer that predated this revision.
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_sender_account_revision ON server_sender_accounts;
CREATE TRIGGER guard_sender_account_revision BEFORE INSERT ON server_sender_accounts
 FOR EACH ROW EXECUTE FUNCTION guard_sender_account_revision();

CREATE OR REPLACE FUNCTION guard_confirmation_mail_sender() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE selected server_sender_accounts%ROWTYPE;
BEGIN
 IF TG_OP='UPDATE' AND (OLD.tenant_id,OLD.company_id,OLD.archive_id,OLD.actor_id) IS DISTINCT FROM (NEW.tenant_id,NEW.company_id,NEW.archive_id,NEW.actor_id) THEN
   RAISE EXCEPTION 'Immutable mail draft identity' USING ERRCODE='23514';
 END IF;
 IF NEW.sender_id IS NULL THEN RETURN NEW; END IF;
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO selected FROM server_sender_accounts WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id
  AND id=NEW.sender_id AND (scope='company' OR owner_id=NEW.actor_id) ORDER BY revision DESC LIMIT 1;
 IF NOT FOUND OR NOT selected.active OR selected.revision IS DISTINCT FROM NEW.sender_revision THEN
   RAISE EXCEPTION 'Invalid or stale mail sender binding' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_confirmation_mail_sender ON confirmation_mail_drafts;
CREATE TRIGGER guard_confirmation_mail_sender BEFORE INSERT OR UPDATE ON confirmation_mail_drafts
 FOR EACH ROW EXECUTE FUNCTION guard_confirmation_mail_sender();


-- Dispatch fence: company-visible non-content metadata blocks a second send
-- even when another user owns the private draft. Unresolved means unknown.
CREATE TABLE IF NOT EXISTS confirmation_mail_attempts(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 archive_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 mail_revision bigint NOT NULL CHECK(mail_revision>=1), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 UNIQUE(tenant_id,company_id,operation_id,actor_id),
 FOREIGN KEY(tenant_id,company_id,archive_id) REFERENCES confirmation_archive(tenant_id,company_id,id)
);
CREATE INDEX IF NOT EXISTS confirmation_mail_attempt_archive ON confirmation_mail_attempts(tenant_id,company_id,archive_id,created_at DESC);
CREATE TABLE IF NOT EXISTS confirmation_mail_attempt_details(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL, actor_id uuid NOT NULL,
 sender_id uuid NOT NULL, sender_revision bigint NOT NULL,
 from_address text NOT NULL CHECK(length(from_address) BETWEEN 3 AND 320),
 recipient text NOT NULL CHECK(length(recipient) BETWEEN 3 AND 320),
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 240),
 body text NOT NULL CHECK(length(body)<=20000),
 pdf_sha256 char(64) NOT NULL CHECK(pdf_sha256 ~ '^[0-9a-f]{64}$'),
 draft_sha256 char(64) NOT NULL CHECK(draft_sha256 ~ '^[0-9a-f]{64}$'),
 mime_sha256 char(64) NOT NULL CHECK(mime_sha256 ~ '^[0-9a-f]{64}$'),
 message_id text NOT NULL CHECK(length(message_id) BETWEEN 3 AND 150),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,operation_id,actor_id) REFERENCES confirmation_mail_attempts(tenant_id,company_id,operation_id,actor_id),
 FOREIGN KEY(tenant_id,company_id,sender_id,sender_revision) REFERENCES server_sender_accounts(tenant_id,company_id,id,revision)
);
CREATE TABLE IF NOT EXISTS confirmation_mail_attempt_results(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 state text NOT NULL CHECK(state IN ('accepted','not_sent','unknown')),
 completed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,operation_id) REFERENCES confirmation_mail_attempts(tenant_id,company_id,operation_id)
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['confirmation_mail_attempts','confirmation_mail_attempt_results','confirmation_mail_attempt_details'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',t);
  IF t='confirmation_mail_attempt_details' THEN
   EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING(tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true) AND actor_id::text=current_setting(''sortware.mail_draft_actor'',true)) WITH CHECK(tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true) AND actor_id::text=current_setting(''sortware.mail_draft_actor'',true))',t);
  ELSE
   EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING(tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK(tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',t);
  END IF;
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_mail_dispatch ON %I',t);
  EXECUTE format('CREATE TRIGGER immutable_mail_dispatch BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',t);
 END LOOP;
END $$;

CREATE OR REPLACE FUNCTION guard_confirmation_mail_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.actor_id::text IS DISTINCT FROM current_setting('sortware.mail_draft_actor',true) THEN
  RAISE EXCEPTION 'Invalid dispatch actor' USING ERRCODE='23514';
 END IF;
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM confirmation_mail_attempts a LEFT JOIN confirmation_mail_attempt_results r USING(tenant_id,company_id,operation_id)
  WHERE a.tenant_id=NEW.tenant_id AND a.company_id=NEW.company_id AND a.archive_id=NEW.archive_id
    AND COALESCE(r.state,'unknown')<>'not_sent') THEN
  RAISE EXCEPTION 'An accepted or uncertain dispatch already exists' USING ERRCODE='23514';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM confirmation_mail_drafts d WHERE d.tenant_id=NEW.tenant_id AND d.company_id=NEW.company_id
  AND d.archive_id=NEW.archive_id AND d.actor_id=NEW.actor_id AND d.revision=NEW.mail_revision AND d.sender_id IS NOT NULL) THEN
  RAISE EXCEPTION 'Mail draft not available at revision' USING ERRCODE='23514';
 END IF;
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_confirmation_mail_attempt ON confirmation_mail_attempts;
CREATE TRIGGER guard_confirmation_mail_attempt BEFORE INSERT ON confirmation_mail_attempts
 FOR EACH ROW EXECUTE FUNCTION guard_confirmation_mail_attempt();

CREATE OR REPLACE FUNCTION guard_confirmation_mail_attempt_details() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE current_sender server_sender_accounts%ROWTYPE;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM confirmation_mail_attempts a
  JOIN confirmation_mail_drafts d ON (d.tenant_id,d.company_id,d.archive_id,d.actor_id,d.revision)=(a.tenant_id,a.company_id,a.archive_id,a.actor_id,a.mail_revision)
  JOIN confirmation_archive c ON (c.tenant_id,c.company_id,c.id)=(a.tenant_id,a.company_id,a.archive_id)
  WHERE (a.tenant_id,a.company_id,a.operation_id,a.actor_id)=(NEW.tenant_id,NEW.company_id,NEW.operation_id,NEW.actor_id)
  AND (d.sender_id,d.sender_revision,d.recipient,d.subject,d.body,c.pdf_sha256)=(NEW.sender_id,NEW.sender_revision,NEW.recipient,NEW.subject,NEW.body,NEW.pdf_sha256)) THEN
  RAISE EXCEPTION 'Dispatch snapshot differs from saved draft' USING ERRCODE='23514';
 END IF;
 SELECT * INTO current_sender FROM server_sender_accounts WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id
  AND id=NEW.sender_id AND (scope='company' OR owner_id=NEW.actor_id) ORDER BY revision DESC LIMIT 1;
 IF NOT FOUND OR NOT current_sender.active OR current_sender.revision<>NEW.sender_revision OR current_sender.address<>NEW.from_address THEN
  RAISE EXCEPTION 'Invalid dispatch sender revision' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_confirmation_mail_attempt_details ON confirmation_mail_attempt_details;
CREATE TRIGGER guard_confirmation_mail_attempt_details BEFORE INSERT ON confirmation_mail_attempt_details
 FOR EACH ROW EXECUTE FUNCTION guard_confirmation_mail_attempt_details();


-- The system outcome must reference an existing, actor-owned frozen payload.
CREATE OR REPLACE FUNCTION guard_confirmation_mail_attempt_result() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM confirmation_mail_attempt_details d WHERE d.tenant_id=NEW.tenant_id AND d.company_id=NEW.company_id
  AND d.operation_id=NEW.operation_id AND d.actor_id::text=current_setting('sortware.mail_draft_actor',true)) THEN
  RAISE EXCEPTION 'Dispatch outcome has no scoped actor payload' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_confirmation_mail_attempt_result ON confirmation_mail_attempt_results;
CREATE TRIGGER guard_confirmation_mail_attempt_result BEFORE INSERT ON confirmation_mail_attempt_results
 FOR EACH ROW EXECUTE FUNCTION guard_confirmation_mail_attempt_result();
