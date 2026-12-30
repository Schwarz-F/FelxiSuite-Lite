-- Company-scoped suggestions only; no provider credentials, URLs or booking.
CREATE TABLE IF NOT EXISTS travel_provider_list_versions (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,revision), UNIQUE(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
ALTER TABLE travel_provider_list_versions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON travel_provider_list_versions;
CREATE POLICY sortware_scope ON travel_provider_list_versions FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
DROP TRIGGER IF EXISTS immutable_travel_provider_lists ON travel_provider_list_versions;
CREATE TRIGGER immutable_travel_provider_lists BEFORE UPDATE OR DELETE ON travel_provider_list_versions
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
