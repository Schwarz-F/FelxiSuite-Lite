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

-- Warehouse administrative metadata, independent of immutable movement history.
CREATE TABLE IF NOT EXISTS inventory_site_details (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, site_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'),
 PRIMARY KEY(tenant_id,company_id,site_id),
 FOREIGN KEY(tenant_id,company_id,site_id) REFERENCES inventory_sites(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS inventory_site_detail_commands (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id), site_id uuid NOT NULL,
 fingerprint char(64) NOT NULL, response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,site_id) REFERENCES inventory_sites(tenant_id,company_id,id)
);
ALTER TABLE inventory_site_details ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_site_details;
CREATE POLICY sortware_scope ON inventory_site_details FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE inventory_site_detail_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_site_detail_commands;
CREATE POLICY sortware_scope ON inventory_site_detail_commands FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));

-- Central incoming purchase drafts. No issued PO number or inventory effect.
CREATE TABLE IF NOT EXISTS purchase_drafts (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND (data->>'status') IS NOT DISTINCT FROM 'draft'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id), FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS purchase_draft_commands (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id), draft_id uuid NOT NULL,
 fingerprint char(64) NOT NULL, response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,draft_id) REFERENCES purchase_drafts(tenant_id,company_id,id)
);
ALTER TABLE purchase_drafts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON purchase_drafts;
CREATE POLICY sortware_scope ON purchase_drafts FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE purchase_draft_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON purchase_draft_commands;
CREATE POLICY sortware_scope ON purchase_draft_commands FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));

-- Immutable internal confirmation, explicitly not an issued purchase order.
CREATE TABLE IF NOT EXISTS purchase_internal_confirmations (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, draft_id uuid NOT NULL,
 draft_revision bigint NOT NULL CHECK(draft_revision>0), operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id), issuer text NOT NULL CHECK(length(btrim(issuer)) BETWEEN 1 AND 160),
 internal_reference uuid NOT NULL UNIQUE, snapshot_sha256 char(64) NOT NULL,
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object' AND (snapshot->>'status') IS NOT DISTINCT FROM 'draft'),
 confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,draft_id), UNIQUE(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,draft_id) REFERENCES purchase_drafts(tenant_id,company_id,id)
);
ALTER TABLE purchase_internal_confirmations ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON purchase_internal_confirmations;
CREATE POLICY sortware_scope ON purchase_internal_confirmations FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
CREATE OR REPLACE FUNCTION protect_confirmed_purchase_draft() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM purchase_internal_confirmations c WHERE c.tenant_id=OLD.tenant_id AND c.company_id=OLD.company_id AND c.draft_id=OLD.id) THEN
  RAISE EXCEPTION 'Confirmed purchase draft is immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS purchase_draft_confirmation_guard ON purchase_drafts;
CREATE TRIGGER purchase_draft_confirmation_guard BEFORE UPDATE OR DELETE ON purchase_drafts FOR EACH ROW EXECUTE FUNCTION protect_confirmed_purchase_draft();
