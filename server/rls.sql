-- RLS für Fach-/Entwurfsdaten. Eigentümer bleibt expliziter Migrations-/Adminpfad.
-- Kein FORCE: der normale API-Prozess muss gesonderte NOBYPASSRLS-Rolle nutzen.
ALTER TABLE resource_records ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON resource_records;
CREATE POLICY sortware_scope ON resource_records FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE resource_scope_cursor ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON resource_scope_cursor;
CREATE POLICY sortware_scope ON resource_scope_cursor FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE resource_events ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON resource_events;
CREATE POLICY sortware_scope ON resource_events FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE resource_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON resource_commands;
CREATE POLICY sortware_scope ON resource_commands FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE order_drafts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON order_drafts;
CREATE POLICY sortware_scope ON order_drafts FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE order_draft_products ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON order_draft_products;
CREATE POLICY sortware_scope ON order_draft_products FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE order_draft_cursor ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON order_draft_cursor;
CREATE POLICY sortware_scope ON order_draft_cursor FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE order_draft_events ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON order_draft_events;
CREATE POLICY sortware_scope ON order_draft_events FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE order_draft_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON order_draft_commands;
CREATE POLICY sortware_scope ON order_draft_commands FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));


ALTER TABLE draft_attachment_blobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON draft_attachment_blobs;
CREATE POLICY sortware_scope ON draft_attachment_blobs FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));

ALTER TABLE draft_attachments ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON draft_attachments;
CREATE POLICY sortware_scope ON draft_attachments FOR ALL USING (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text = current_setting('sortware.tenant_id',true) AND company_id::text = current_setting('sortware.company_id',true));
