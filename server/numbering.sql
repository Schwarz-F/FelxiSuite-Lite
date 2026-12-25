-- Internal allocator only. No issuance route or runtime grants in this pilot.
CREATE TABLE IF NOT EXISTS document_number_series (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 series text NOT NULL CHECK(series ~ '^[A-Z][A-Z0-9_-]{0,39}$'),
 period text NOT NULL CHECK(period ~ '^[0-9]{4}(-((0[1-9])|(1[0-2])))?$'),
 prefix text NOT NULL CHECK(prefix ~ '^[A-Z][A-Z0-9_-]{0,19}$'),
 width smallint NOT NULL CHECK(width BETWEEN 2 AND 12),
 last_value bigint NOT NULL DEFAULT 0 CHECK(last_value BETWEEN 0 AND 999999999999),
 PRIMARY KEY(tenant_id,company_id,series,period),
 UNIQUE(tenant_id,company_id,period,prefix),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS document_number_allocations (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 operation_id uuid NOT NULL,
 record_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 series text NOT NULL,
 period text NOT NULL,
 counter bigint NOT NULL CHECK(counter BETWEEN 1 AND 999999999999),
 number text NOT NULL CHECK(length(number) BETWEEN 9 AND 44),
 allocated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 UNIQUE(tenant_id,company_id,record_id),
 UNIQUE(tenant_id,company_id,series,period,counter),
 UNIQUE(tenant_id,company_id,number),
 FOREIGN KEY(tenant_id,company_id,series,period)
  REFERENCES document_number_series(tenant_id,company_id,series,period)
);
-- Defense in depth for any later, separately approved non-owner runtime grants.
ALTER TABLE document_number_series ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON document_number_series;
CREATE POLICY sortware_scope ON document_number_series FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE document_number_allocations ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON document_number_allocations;
CREATE POLICY sortware_scope ON document_number_allocations FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
