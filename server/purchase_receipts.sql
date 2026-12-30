-- Explicit opt-in; fresh confirmation assertion only. Never backfill.
CREATE TABLE IF NOT EXISTS purchase_receipt_initializations (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, draft_id uuid NOT NULL,
 draft_revision bigint NOT NULL CHECK(draft_revision>0),
 confirmation_operation_id uuid NOT NULL,
 snapshot_sha256 text NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 source_kind text NOT NULL CHECK(source_kind IN ('suppliers','customers','company-profile')),
 source_id uuid NOT NULL, source_revision bigint NOT NULL CHECK(source_revision>0),
 actor_id uuid NOT NULL REFERENCES server_users(id),
 no_prior_receipts boolean NOT NULL CHECK(no_prior_receipts IS TRUE),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,draft_id),
 UNIQUE(tenant_id,company_id,draft_id,source_kind,source_id),
 UNIQUE(tenant_id,company_id,confirmation_operation_id),
 FOREIGN KEY(tenant_id,company_id,draft_id) REFERENCES purchase_internal_confirmations(tenant_id,company_id,draft_id),
 FOREIGN KEY(tenant_id,company_id,confirmation_operation_id) REFERENCES purchase_internal_confirmations(tenant_id,company_id,operation_id)
);
CREATE TABLE IF NOT EXISTS purchase_receipt_events (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,draft_id uuid NOT NULL,
 receipt_revision bigint NOT NULL CHECK(receipt_revision BETWEEN 1 AND 1000),
 operation_id uuid NOT NULL,actor_id uuid NOT NULL REFERENCES server_users(id),
 source_kind text NOT NULL,source_id uuid NOT NULL,site_id uuid NOT NULL,
 delivery_reference text NOT NULL CHECK(length(btrim(delivery_reference)) BETWEEN 1 AND 160),
 evidence_sha256 text NOT NULL CHECK(evidence_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 text NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 response_sha256 text NOT NULL CHECK(response_sha256 ~ '^[0-9a-f]{64}$'),
 response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 UNIQUE(tenant_id,company_id,draft_id,receipt_revision),
 UNIQUE(tenant_id,company_id,source_kind,source_id,evidence_sha256),
 FOREIGN KEY(tenant_id,company_id,draft_id,source_kind,source_id)
   REFERENCES purchase_receipt_initializations(tenant_id,company_id,draft_id,source_kind,source_id),
 FOREIGN KEY(tenant_id,company_id,site_id) REFERENCES inventory_sites(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS purchase_receipt_positions (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,operation_id uuid NOT NULL,
 position integer NOT NULL CHECK(position BETWEEN 0 AND 199),
 product_id uuid NOT NULL,product_revision bigint NOT NULL CHECK(product_revision>0),
 quantity numeric(16,3) NOT NULL CHECK(quantity>0 AND quantity<=1000000),
 inventory_operation_id uuid NOT NULL, inventory_entry_no smallint NOT NULL DEFAULT 1 CHECK(inventory_entry_no=1),
 PRIMARY KEY(tenant_id,company_id,operation_id,position),
 UNIQUE(tenant_id,company_id,inventory_operation_id),
 FOREIGN KEY(tenant_id,company_id,operation_id) REFERENCES purchase_receipt_events(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,inventory_operation_id,inventory_entry_no)
   REFERENCES inventory_journal(tenant_id,company_id,operation_id,entry_no)
);
ALTER TABLE purchase_receipt_initializations ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_receipt_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_receipt_positions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON purchase_receipt_initializations;
DROP POLICY IF EXISTS sortware_scope ON purchase_receipt_events;
DROP POLICY IF EXISTS sortware_scope ON purchase_receipt_positions;
CREATE POLICY sortware_scope ON purchase_receipt_initializations FOR ALL USING
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
CREATE POLICY sortware_scope ON purchase_receipt_events FOR ALL USING
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
CREATE POLICY sortware_scope ON purchase_receipt_positions FOR ALL USING
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
CREATE OR REPLACE FUNCTION prevent_purchase_receipt_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Purchase receipt ledger is append-only' USING ERRCODE='23514';
END $$;
DROP TRIGGER IF EXISTS purchase_receipt_init_immutable ON purchase_receipt_initializations;
CREATE TRIGGER purchase_receipt_init_immutable BEFORE UPDATE OR DELETE ON purchase_receipt_initializations
 FOR EACH ROW EXECUTE FUNCTION prevent_purchase_receipt_mutation();
DROP TRIGGER IF EXISTS purchase_receipt_event_immutable ON purchase_receipt_events;
CREATE TRIGGER purchase_receipt_event_immutable BEFORE UPDATE OR DELETE ON purchase_receipt_events
 FOR EACH ROW EXECUTE FUNCTION prevent_purchase_receipt_mutation();
DROP TRIGGER IF EXISTS purchase_receipt_position_immutable ON purchase_receipt_positions;
CREATE TRIGGER purchase_receipt_position_immutable BEFORE UPDATE OR DELETE ON purchase_receipt_positions
 FOR EACH ROW EXECUTE FUNCTION prevent_purchase_receipt_mutation();
