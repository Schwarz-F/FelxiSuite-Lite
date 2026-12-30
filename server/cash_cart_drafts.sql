-- One actor-owned unbooked POS draft; no financial or stock authority.
CREATE TABLE IF NOT EXISTS cash_cart_draft_versions (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 revision bigint NOT NULL CHECK(revision>0), operation_id uuid NOT NULL,
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,revision),
 UNIQUE(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
ALTER TABLE cash_cart_draft_versions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON cash_cart_draft_versions;
CREATE POLICY sortware_scope ON cash_cart_draft_versions FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND actor_id::text=current_setting('sortware.cash_cart_actor',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)
       AND actor_id::text=current_setting('sortware.cash_cart_actor',true));
DROP TRIGGER IF EXISTS immutable_cash_cart_draft ON cash_cart_draft_versions;
CREATE TRIGGER immutable_cash_cart_draft BEFORE UPDATE OR DELETE ON cash_cart_draft_versions
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
