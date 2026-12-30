-- Additive count-reconciliation pilot. Existing ledger rows are never rewritten.
ALTER TABLE inventory_journal DROP CONSTRAINT IF EXISTS inventory_journal_action_check;
ALTER TABLE inventory_journal ADD CONSTRAINT inventory_journal_action_check
 CHECK(action IN ('receipt','reserve','release','issue','transfer_out','transfer_in','count_in','count_out'));
-- Preserve the older NOT VALID historical-audit policy and exact prior rules.
ALTER TABLE inventory_journal DROP CONSTRAINT IF EXISTS inventory_journal_delta_matches_action;
ALTER TABLE inventory_journal ADD CONSTRAINT inventory_journal_delta_matches_action CHECK (
 CASE action
  WHEN 'receipt' THEN on_hand_after=on_hand_before+qty AND reserved_after=reserved_before
  WHEN 'reserve' THEN on_hand_after=on_hand_before AND reserved_after=reserved_before+qty
  WHEN 'release' THEN on_hand_after=on_hand_before AND reserved_after=reserved_before-qty
  WHEN 'transfer_out' THEN on_hand_after=on_hand_before-qty AND reserved_after=reserved_before
  WHEN 'transfer_in' THEN on_hand_after=on_hand_before+qty AND reserved_after=reserved_before
  WHEN 'issue' THEN on_hand_after=on_hand_before-qty AND reserved_after IN (reserved_before,reserved_before-qty)
  WHEN 'count_in' THEN on_hand_after=on_hand_before+qty AND reserved_after=reserved_before
  WHEN 'count_out' THEN on_hand_after=on_hand_before-qty AND reserved_after=reserved_before
  ELSE false
 END) NOT VALID;
CREATE TABLE IF NOT EXISTS inventory_count_receipts (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id), site_id uuid NOT NULL,
 count_reference uuid NOT NULL UNIQUE,
 fingerprint char(64) NOT NULL CHECK(fingerprint ~ '^[0-9a-f]{64}$'),
 response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,site_id) REFERENCES inventory_sites(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS inventory_count_positions (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 product_id uuid NOT NULL, product_revision bigint NOT NULL CHECK(product_revision>0), movement_revision bigint NOT NULL CHECK(movement_revision>=0),
 previous_quantity numeric(16,3) NOT NULL CHECK(previous_quantity BETWEEN 0 AND 1000000000000),
 counted_quantity numeric(16,3) NOT NULL CHECK(counted_quantity BETWEEN 0 AND 1000000000000),
 reserved_quantity numeric(16,3) NOT NULL CHECK(reserved_quantity BETWEEN 0 AND LEAST(previous_quantity,counted_quantity)),
 inventory_operation_id uuid, inventory_entry_no smallint CHECK(inventory_entry_no=1),
 CHECK((previous_quantity=counted_quantity AND inventory_operation_id IS NULL AND inventory_entry_no IS NULL) OR
       (previous_quantity<>counted_quantity AND inventory_operation_id IS NOT NULL AND inventory_entry_no IS NOT NULL)),
 PRIMARY KEY(tenant_id,company_id,operation_id,product_id), UNIQUE(tenant_id,company_id,inventory_operation_id),
 FOREIGN KEY(tenant_id,company_id,operation_id) REFERENCES inventory_count_receipts(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,inventory_operation_id,inventory_entry_no) REFERENCES inventory_journal(tenant_id,company_id,operation_id,entry_no)
);
ALTER TABLE inventory_count_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory_count_positions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON inventory_count_receipts;
CREATE POLICY sortware_scope ON inventory_count_receipts FOR ALL USING
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
DROP POLICY IF EXISTS sortware_scope ON inventory_count_positions;
CREATE POLICY sortware_scope ON inventory_count_positions FOR ALL USING
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
CREATE OR REPLACE FUNCTION prevent_inventory_count_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Inventory count proof is append-only' USING ERRCODE='23514';
END $$;
DROP TRIGGER IF EXISTS inventory_count_receipt_immutable ON inventory_count_receipts;
CREATE TRIGGER inventory_count_receipt_immutable BEFORE UPDATE OR DELETE ON inventory_count_receipts FOR EACH ROW EXECUTE FUNCTION prevent_inventory_count_mutation();
DROP TRIGGER IF EXISTS inventory_count_position_immutable ON inventory_count_positions;
CREATE TRIGGER inventory_count_position_immutable BEFORE UPDATE OR DELETE ON inventory_count_positions FOR EACH ROW EXECUTE FUNCTION prevent_inventory_count_mutation();
