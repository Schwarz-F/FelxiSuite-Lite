-- INTERNAL nonfinancial Bestellung snapshot; no API/runtime grants or legal issuance.
ALTER TABLE order_drafts ADD COLUMN IF NOT EXISTS locked_by_confirmation boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS document_number_confirmation_binding_unique
 ON document_number_allocations(tenant_id,company_id,operation_id,record_id,number);
CREATE TABLE IF NOT EXISTS confirmed_orders (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 id uuid NOT NULL,
 draft_revision bigint NOT NULL CHECK(draft_revision>0),
 operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 number text NOT NULL,
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object' AND (snapshot->>'status') IS NOT DISTINCT FROM 'confirmed_internal' AND (snapshot->>'kind') IS NOT DISTINCT FROM 'Bestellung'),
 confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id),
 UNIQUE(tenant_id,company_id,operation_id),
 UNIQUE(tenant_id,company_id,number),
 FOREIGN KEY(tenant_id,company_id,id) REFERENCES order_drafts(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,operation_id,id,number)
  REFERENCES document_number_allocations(tenant_id,company_id,operation_id,record_id,number)
);
CREATE TABLE IF NOT EXISTS confirmed_order_attachments (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 order_id uuid NOT NULL,
 attachment_id uuid NOT NULL,
 sha256 text NOT NULL,
 PRIMARY KEY(tenant_id,company_id,order_id,attachment_id),
 FOREIGN KEY(tenant_id,company_id,order_id) REFERENCES confirmed_orders(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,sha256) REFERENCES draft_attachment_blobs(tenant_id,company_id,sha256)
);
CREATE TABLE IF NOT EXISTS confirmed_order_events (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 order_id uuid NOT NULL,
 operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 action text NOT NULL CHECK(action='confirmed_internal'),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,order_id),
 FOREIGN KEY(tenant_id,company_id,order_id) REFERENCES confirmed_orders(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,operation_id) REFERENCES confirmed_orders(tenant_id,company_id,operation_id)
);
CREATE OR REPLACE FUNCTION reject_confirmed_order_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Immutable confirmed order record' USING ERRCODE='23514';
END;
$$;
DROP TRIGGER IF EXISTS immutable_confirmed_order ON confirmed_orders;
CREATE TRIGGER immutable_confirmed_order BEFORE UPDATE OR DELETE ON confirmed_orders
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_confirmed_attachment ON confirmed_order_attachments;
CREATE TRIGGER immutable_confirmed_attachment BEFORE UPDATE OR DELETE ON confirmed_order_attachments
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_confirmed_event ON confirmed_order_events;
CREATE TRIGGER immutable_confirmed_event BEFORE UPDATE OR DELETE ON confirmed_order_events
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION reject_locked_draft_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.locked_by_confirmation THEN
  RAISE EXCEPTION 'Draft already internally confirmed' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS immutable_confirmed_draft ON order_drafts;
CREATE TRIGGER immutable_confirmed_draft BEFORE UPDATE OR DELETE ON order_drafts
 FOR EACH ROW EXECUTE FUNCTION reject_locked_draft_mutation();
-- Future reviewed API may get read-only grants; none are added now.
ALTER TABLE confirmed_orders ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON confirmed_orders;
CREATE POLICY sortware_scope ON confirmed_orders FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE confirmed_order_attachments ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON confirmed_order_attachments;
CREATE POLICY sortware_scope ON confirmed_order_attachments FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE confirmed_order_events ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON confirmed_order_events;
CREATE POLICY sortware_scope ON confirmed_order_events FOR ALL
 USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
