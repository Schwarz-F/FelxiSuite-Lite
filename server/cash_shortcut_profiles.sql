-- Company-scoped configuration, never a cash transaction.
CREATE TABLE IF NOT EXISTS cash_shortcut_profile_versions(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>=1),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND octet_length(data::text)<=200000),
 actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,revision), UNIQUE(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
ALTER TABLE cash_shortcut_profile_versions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON cash_shortcut_profile_versions;
CREATE POLICY sortware_scope ON cash_shortcut_profile_versions FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON cash_shortcut_profile_versions FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_cash_shortcut_profile ON cash_shortcut_profile_versions;
CREATE TRIGGER immutable_cash_shortcut_profile BEFORE UPDATE OR DELETE ON cash_shortcut_profile_versions FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_cash_shortcut_profile_truncate ON cash_shortcut_profile_versions;
CREATE TRIGGER immutable_cash_shortcut_profile_truncate BEFORE TRUNCATE ON cash_shortcut_profile_versions FOR EACH STATEMENT EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION guard_cash_shortcut_profile_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous bigint;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT max(revision) INTO previous FROM cash_shortcut_profile_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 IF NEW.revision<>coalesce(previous,0)+1 THEN
   RAISE EXCEPTION 'Invalid shortcut configuration revision' USING ERRCODE='23514';
 END IF;
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_cash_shortcut_profile ON cash_shortcut_profile_versions;
CREATE TRIGGER guard_cash_shortcut_profile BEFORE INSERT ON cash_shortcut_profile_versions FOR EACH ROW EXECUTE FUNCTION guard_cash_shortcut_profile_revision();
