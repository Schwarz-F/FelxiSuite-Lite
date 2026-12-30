-- Named EUR denomination templates only. Never a counted cash balance or session.
CREATE OR REPLACE FUNCTION cash_float_profile_total_cents(counts jsonb) RETURNS bigint LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE label text; item jsonb; cents bigint; pieces bigint; total bigint:=0;
BEGIN
 IF jsonb_typeof(counts)<>'object' THEN RETURN NULL; END IF;
 FOR label,item IN SELECT key,value FROM jsonb_each(counts) LOOP
   cents:=CASE label WHEN '500 €' THEN 50000 WHEN '200 €' THEN 20000 WHEN '100 €' THEN 10000 WHEN '50 €' THEN 5000 WHEN '20 €' THEN 2000 WHEN '10 €' THEN 1000 WHEN '5 €' THEN 500 WHEN '2 €' THEN 200 WHEN '1 €' THEN 100 WHEN '50 ct' THEN 50 WHEN '20 ct' THEN 20 WHEN '10 ct' THEN 10 WHEN '5 ct' THEN 5 WHEN '2 ct' THEN 2 WHEN '1 ct' THEN 1 ELSE NULL END;
   IF cents IS NULL OR jsonb_typeof(item)<>'number' OR item::text !~ '^[1-9][0-9]{0,5}$' THEN RETURN NULL; END IF;
   pieces:=(item::text)::bigint;IF pieces>100000 THEN RETURN NULL; END IF;
   total:=total+cents*pieces;
 END LOOP;
 RETURN total;
END $$;
CREATE TABLE IF NOT EXISTS cash_float_profile_names(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 120 AND octet_length(name)<=480 AND name=btrim(name)),
 name_key text NOT NULL CHECK(length(name_key) BETWEEN 1 AND 480),
 currency text NOT NULL CHECK(currency='EUR'),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,name_key),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS cash_float_profile_versions(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>=1),
 status text NOT NULL CHECK(status IN ('active','archived')),
 counts jsonb NOT NULL,
 total_cents bigint GENERATED ALWAYS AS (cash_float_profile_total_cents(counts)) STORED NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id,revision), UNIQUE(tenant_id,company_id,id,revision,actor_id),
 FOREIGN KEY(tenant_id,company_id,id) REFERENCES cash_float_profile_names(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS cash_float_profile_commands(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id), profile_id uuid NOT NULL, profile_revision bigint NOT NULL,
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,profile_id,profile_revision,actor_id) REFERENCES cash_float_profile_versions(tenant_id,company_id,id,revision,actor_id)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['cash_float_profile_names','cash_float_profile_versions','cash_float_profile_commands'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',tab);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_cash_float_profile ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_cash_float_profile BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_cash_float_profile_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous cash_float_profile_versions%ROWTYPE;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO previous FROM cash_float_profile_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
   IF NEW.revision<>previous.revision+1 OR previous.status='archived' OR (NEW.status='archived' AND NEW.counts<>previous.counts) THEN
      RAISE EXCEPTION 'Invalid cash float profile revision or archive' USING ERRCODE='23514';
   END IF;
 ELSE
   IF NEW.revision<>1 OR NEW.status<>'active' THEN RAISE EXCEPTION 'Invalid initial cash float profile' USING ERRCODE='23514'; END IF;
 END IF;
 -- A stale repeatable-read writer cannot append against a pre-update snapshot.
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_cash_float_profile ON cash_float_profile_versions;
CREATE TRIGGER guard_cash_float_profile BEFORE INSERT ON cash_float_profile_versions FOR EACH ROW EXECUTE FUNCTION guard_cash_float_profile_revision();
