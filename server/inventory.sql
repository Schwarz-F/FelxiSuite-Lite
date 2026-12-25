-- INTERNAL foundation only. Admin/test fixtures define sites; no HTTP/runtime grants.
CREATE TABLE IF NOT EXISTS inventory_sites (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 id uuid NOT NULL,
 name text NOT NULL CHECK(length(btrim(name)) BETWEEN 1 AND 160),
 active boolean NOT NULL DEFAULT true,
 PRIMARY KEY(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS inventory_site_name_unique
 ON inventory_sites(tenant_id,company_id,lower(name));
CREATE TABLE IF NOT EXISTS inventory_balances (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 site_id uuid NOT NULL,
 product_id uuid NOT NULL,
 product_kind text GENERATED ALWAYS AS ('products'::text) STORED,
 on_hand numeric(16,3) NOT NULL DEFAULT 0 CHECK(on_hand BETWEEN 0 AND 1000000000000),
 reserved numeric(16,3) NOT NULL DEFAULT 0 CHECK(reserved>=0 AND reserved<=on_hand),
 PRIMARY KEY(tenant_id,company_id,site_id,product_id),
 FOREIGN KEY(tenant_id,company_id,site_id) REFERENCES inventory_sites(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,product_kind,product_id)
  REFERENCES resource_records(tenant_id,company_id,kind,id)
);
CREATE TABLE IF NOT EXISTS inventory_reservations (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 id uuid NOT NULL,
 site_id uuid NOT NULL,
 product_id uuid NOT NULL,
 original_qty numeric(16,3) NOT NULL CHECK(original_qty>0),
 remaining numeric(16,3) NOT NULL CHECK(remaining>=0 AND remaining<=original_qty),
 PRIMARY KEY(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,site_id,product_id)
  REFERENCES inventory_balances(tenant_id,company_id,site_id,product_id)
);
CREATE TABLE IF NOT EXISTS inventory_commands (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 fingerprint char(64) NOT NULL,
 intent jsonb NOT NULL CHECK(jsonb_typeof(intent)='object'),
 response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS inventory_journal (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 operation_id uuid NOT NULL,
 entry_no smallint NOT NULL CHECK(entry_no BETWEEN 1 AND 2),
 site_id uuid NOT NULL,
 product_id uuid NOT NULL,
 action text NOT NULL CHECK(action IN ('receipt','reserve','release','issue','transfer_out','transfer_in')),
 qty numeric(16,3) NOT NULL CHECK(qty>0),
 on_hand_before numeric(16,3) NOT NULL CHECK(on_hand_before>=0),
 on_hand_after numeric(16,3) NOT NULL CHECK(on_hand_after>=0),
 reserved_before numeric(16,3) NOT NULL CHECK(reserved_before>=0 AND reserved_before<=on_hand_before),
 reserved_after numeric(16,3) NOT NULL CHECK(reserved_after>=0 AND reserved_after<=on_hand_after),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id,entry_no),
 FOREIGN KEY(tenant_id,company_id,operation_id) REFERENCES inventory_commands(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,site_id,product_id)
  REFERENCES inventory_balances(tenant_id,company_id,site_id,product_id)
);
CREATE INDEX IF NOT EXISTS inventory_reservation_balance_idx
 ON inventory_reservations(tenant_id,company_id,site_id,product_id);
CREATE INDEX IF NOT EXISTS inventory_journal_balance_idx
 ON inventory_journal(tenant_id,company_id,site_id,product_id);
-- Future scoped non-owner grants, only after an authorized stock workflow.
ALTER TABLE inventory_sites ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_sites;
CREATE POLICY sortware_scope ON inventory_sites FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE inventory_balances ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_balances;
CREATE POLICY sortware_scope ON inventory_balances FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE inventory_reservations ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_reservations;
CREATE POLICY sortware_scope ON inventory_reservations FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE inventory_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_commands;
CREATE POLICY sortware_scope ON inventory_commands FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE inventory_journal ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_journal;
CREATE POLICY sortware_scope ON inventory_journal FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
