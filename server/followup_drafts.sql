-- Non-issued, immutable initial document-draft snapshots, never a financial document.
CREATE TABLE IF NOT EXISTS followup_drafts(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 parent_id uuid NOT NULL, parent_revision bigint NOT NULL CHECK(parent_revision>=2),
 kind text NOT NULL CONSTRAINT followup_drafts_kind_check CHECK(kind IN ('Bestellbestätigung','Lieferschein','Leistungsnachweis','Rechnung')),
 operation_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object' AND snapshot->>'status' IS NOT DISTINCT FROM 'followup_draft'
  AND snapshot->>'kind' IS NOT DISTINCT FROM kind AND snapshot->>'parent_id' IS NOT DISTINCT FROM parent_id::text
  AND snapshot->'external_issuance' IS NOT DISTINCT FROM 'false'::jsonb AND snapshot->'stock_effect' IS NOT DISTINCT FROM 'false'::jsonb),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id),
 UNIQUE(tenant_id,company_id,parent_id,kind), UNIQUE(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,parent_id) REFERENCES confirmed_orders(tenant_id,company_id,id)
);
ALTER TABLE followup_drafts DROP CONSTRAINT IF EXISTS followup_drafts_kind_check;
ALTER TABLE followup_drafts ADD CONSTRAINT followup_drafts_kind_check CHECK (kind IN ('Bestellbestätigung','Lieferschein','Leistungsnachweis','Rechnung'));
CREATE UNIQUE INDEX IF NOT EXISTS followup_draft_parent_event_identity ON followup_drafts(tenant_id,company_id,parent_id,id);
ALTER TABLE followup_drafts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON followup_drafts;
CREATE POLICY sortware_scope ON followup_drafts FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
DROP TRIGGER IF EXISTS immutable_followup_draft ON followup_drafts;
CREATE TRIGGER immutable_followup_draft BEFORE UPDATE OR DELETE ON followup_drafts
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
-- Same existing company event feed, with a proper child reference and real revision 1.
ALTER TABLE order_draft_events ADD COLUMN IF NOT EXISTS followup_id uuid;
ALTER TABLE order_draft_events DROP CONSTRAINT IF EXISTS order_draft_events_action_check;
ALTER TABLE order_draft_events ADD CONSTRAINT order_draft_events_action_check
 CHECK (action IN ('create','update','followup') AND ((action='followup')=(followup_id IS NOT NULL)));
ALTER TABLE order_draft_events DROP CONSTRAINT IF EXISTS order_draft_event_followup_fk;
ALTER TABLE order_draft_events ADD CONSTRAINT order_draft_event_followup_fk
 FOREIGN KEY(tenant_id,company_id,record_id,followup_id) REFERENCES followup_drafts(tenant_id,company_id,parent_id,id);

-- A frozen business snapshot and its initial entered metadata remain immutable.
-- Subsequent draft-only metadata changes get an independent optimistic revision.
ALTER TABLE followup_drafts ADD COLUMN IF NOT EXISTS initial_details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(initial_details)='object');
CREATE TABLE IF NOT EXISTS followup_draft_details(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>=2), details jsonb NOT NULL CHECK(jsonb_typeof(details)='object'),
 actor_id uuid NOT NULL REFERENCES server_users(id), updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,id) REFERENCES followup_drafts(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS followup_edit_commands(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,id uuid NOT NULL,operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),request_hash char(64) NOT NULL,
 response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,id) REFERENCES followup_drafts(tenant_id,company_id,id)
);
ALTER TABLE followup_draft_details ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON followup_draft_details;
CREATE POLICY sortware_scope ON followup_draft_details FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE followup_edit_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON followup_edit_commands;
CREATE POLICY sortware_scope ON followup_edit_commands FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
DROP TRIGGER IF EXISTS immutable_followup_edit_command ON followup_edit_commands;
CREATE TRIGGER immutable_followup_edit_command BEFORE UPDATE OR DELETE ON followup_edit_commands
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
-- Enforce exact +1 revision and immutable identity also on direct scoped SQL.
CREATE OR REPLACE FUNCTION guard_followup_details_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Cannot delete follow-up details' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.revision<>2 THEN RAISE EXCEPTION 'Initial detail revision must be 2' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF NEW.tenant_id<>OLD.tenant_id OR NEW.company_id<>OLD.company_id OR NEW.id<>OLD.id
    OR NEW.revision<>OLD.revision+1 THEN
    RAISE EXCEPTION 'Invalid follow-up detail revision' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS guarded_followup_details ON followup_draft_details;
CREATE TRIGGER guarded_followup_details BEFORE INSERT OR UPDATE OR DELETE ON followup_draft_details
 FOR EACH ROW EXECUTE FUNCTION guard_followup_details_revision();
