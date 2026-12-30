-- Immutable shared opaque source guards and separate actor-private receipts.
-- No credentials, names/addresses of other actors, message headers or bytes.
CREATE TABLE IF NOT EXISTS mail_inbox_move_guards (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, lock_id uuid NOT NULL,
 source_sha256 char(64) NOT NULL CHECK(source_sha256 ~ '^[0-9a-f]{64}$'), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,lock_id),FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE INDEX IF NOT EXISTS inbox_move_source_guard ON mail_inbox_move_guards(tenant_id,company_id,source_sha256);
CREATE TABLE IF NOT EXISTS mail_inbox_move_attempts (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,actor_id uuid NOT NULL REFERENCES server_users(id),operation_id uuid NOT NULL,lock_id uuid NOT NULL,
 sender_id uuid NOT NULL,sender_revision bigint NOT NULL CHECK(sender_revision>0), folder text NOT NULL CHECK(octet_length(folder) BETWEEN 1 AND 512),
 uid bigint NOT NULL CHECK(uid BETWEEN 1 AND 4294967295),validity bigint NOT NULL CHECK(validity BETWEEN 1 AND 4294967295),
 destination text NOT NULL CHECK(octet_length(destination) BETWEEN 1 AND 512 AND destination<>folder),destination_validity bigint NOT NULL CHECK(destination_validity BETWEEN 1 AND 4294967295),
 mode text NOT NULL CHECK(mode IN ('move','trash')),intent_sha256 char(64) NOT NULL CHECK(intent_sha256 ~ '^[0-9a-f]{64}$'),
 confirmation_sha256 char(64) NOT NULL CHECK(confirmation_sha256 ~ '^[0-9a-f]{64}$'),created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id),UNIQUE(tenant_id,company_id,lock_id),UNIQUE(tenant_id,company_id,actor_id,confirmation_sha256),
 FOREIGN KEY(tenant_id,company_id,lock_id) REFERENCES mail_inbox_move_guards(tenant_id,company_id,lock_id),
 FOREIGN KEY(tenant_id,company_id,sender_id,sender_revision) REFERENCES server_sender_accounts(tenant_id,company_id,id,revision)
);
CREATE INDEX IF NOT EXISTS inbox_move_actor_rate ON mail_inbox_move_attempts(tenant_id,company_id,actor_id,created_at);
CREATE TABLE IF NOT EXISTS mail_inbox_move_results (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,actor_id uuid NOT NULL,operation_id uuid NOT NULL,
 state text NOT NULL CHECK(state IN ('moved','unknown','not_moved')),destination_uid bigint NOT NULL CHECK(destination_uid BETWEEN 0 AND 4294967295),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), CHECK((state='moved')=(destination_uid>0)),
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id), FOREIGN KEY(tenant_id,company_id,actor_id,operation_id) REFERENCES mail_inbox_move_attempts(tenant_id,company_id,actor_id,operation_id)
);
CREATE TABLE IF NOT EXISTS mail_inbox_move_releases (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,lock_id uuid NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,lock_id),FOREIGN KEY(tenant_id,company_id,lock_id) REFERENCES mail_inbox_move_guards(tenant_id,company_id,lock_id)
);
ALTER TABLE mail_inbox_move_guards ENABLE ROW LEVEL SECURITY;
ALTER TABLE mail_inbox_move_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE mail_inbox_move_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE mail_inbox_move_releases ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON mail_inbox_move_guards;
CREATE POLICY sortware_scope ON mail_inbox_move_guards FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
DROP POLICY IF EXISTS sortware_scope ON mail_inbox_move_releases;
CREATE POLICY sortware_scope ON mail_inbox_move_releases FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
DROP POLICY IF EXISTS sortware_scope ON mail_inbox_move_attempts;
CREATE POLICY sortware_scope ON mail_inbox_move_attempts FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
DROP POLICY IF EXISTS sortware_scope ON mail_inbox_move_results;
CREATE POLICY sortware_scope ON mail_inbox_move_results FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true)) WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.mail_draft_actor',true));
-- Shared guard survives runtime restarts and refuses a competing sender alias.
CREATE OR REPLACE FUNCTION reserve_inbox_move_source() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('mail-move:'||NEW.tenant_id::text||':'||NEW.company_id::text||':'||NEW.source_sha256,0));
 IF EXISTS(SELECT 1 FROM mail_inbox_move_guards g LEFT JOIN mail_inbox_move_releases r USING(tenant_id,company_id,lock_id) WHERE g.tenant_id=NEW.tenant_id AND g.company_id=NEW.company_id AND g.source_sha256=NEW.source_sha256 AND r.lock_id IS NULL) THEN
  RAISE EXCEPTION 'IMAP source already reserved or unresolved' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END; $$;
CREATE OR REPLACE FUNCTION release_inbox_move_source() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 -- Invoker RLS restricts attempts/results to the initiating actor; no cross-actor release.
 IF NOT EXISTS(SELECT 1 FROM mail_inbox_move_attempts a JOIN mail_inbox_move_results r USING(tenant_id,company_id,actor_id,operation_id) WHERE a.tenant_id=NEW.tenant_id AND a.company_id=NEW.company_id AND a.lock_id=NEW.lock_id AND r.state='not_moved' AND a.actor_id::text=current_setting('sortware.mail_draft_actor',true)) THEN
  RAISE EXCEPTION 'Only actor-owned definite non-move can release source' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END; $$;
DROP TRIGGER IF EXISTS reserve_inbox_move_source_guard ON mail_inbox_move_guards;
CREATE TRIGGER reserve_inbox_move_source_guard BEFORE INSERT ON mail_inbox_move_guards FOR EACH ROW EXECUTE FUNCTION reserve_inbox_move_source();
DROP TRIGGER IF EXISTS release_inbox_move_source_guard ON mail_inbox_move_releases;
CREATE TRIGGER release_inbox_move_source_guard BEFORE INSERT ON mail_inbox_move_releases FOR EACH ROW EXECUTE FUNCTION release_inbox_move_source();
DROP TRIGGER IF EXISTS immutable_inbox_move_guard ON mail_inbox_move_guards;
CREATE TRIGGER immutable_inbox_move_guard BEFORE UPDATE OR DELETE ON mail_inbox_move_guards FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_inbox_move_attempt ON mail_inbox_move_attempts;
CREATE TRIGGER immutable_inbox_move_attempt BEFORE UPDATE OR DELETE ON mail_inbox_move_attempts FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_inbox_move_result ON mail_inbox_move_results;
CREATE TRIGGER immutable_inbox_move_result BEFORE UPDATE OR DELETE ON mail_inbox_move_results FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_inbox_move_release ON mail_inbox_move_releases;
CREATE TRIGGER immutable_inbox_move_release BEFORE UPDATE OR DELETE ON mail_inbox_move_releases FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
