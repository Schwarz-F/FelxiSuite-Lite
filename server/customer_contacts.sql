CREATE TABLE IF NOT EXISTS customer_contacts (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, customer_id uuid NOT NULL,
 customer_kind text NOT NULL DEFAULT 'customers' CHECK(customer_kind='customers'),
 id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>0),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'),
 deleted boolean NOT NULL DEFAULT false,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,customer_id,id),
 FOREIGN KEY(tenant_id,company_id,customer_kind,customer_id)
 REFERENCES resource_records(tenant_id,company_id,kind,id),
 CHECK(NOT deleted OR data='{}'::jsonb)
);
CREATE TABLE IF NOT EXISTS customer_contact_commands (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, request_hash char(64) NOT NULL,
 response jsonb NOT NULL, status integer NOT NULL CHECK(status IN(200,201)),
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
ALTER TABLE customer_contacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE customer_contact_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON customer_contacts;
DROP POLICY IF EXISTS sortware_scope ON customer_contact_commands;
CREATE POLICY sortware_scope ON customer_contacts FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
CREATE POLICY sortware_scope ON customer_contact_commands FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON customer_contacts, customer_contact_commands FROM PUBLIC;
