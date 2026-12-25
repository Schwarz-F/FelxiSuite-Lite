-- Pilot: separate master-data scope; never a direct financial/stock write.
CREATE TABLE IF NOT EXISTS resource_records (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 kind text NOT NULL CHECK(kind IN ('customers','products','suppliers')),
 id uuid NOT NULL,
 business_number text NOT NULL CHECK(length(business_number) BETWEEN 1 AND 160),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'),
 revision bigint NOT NULL CHECK(revision > 0),
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(tenant_id,company_id,kind,id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS resource_business_number_unique
 ON resource_records(tenant_id,company_id,kind,lower(business_number));
CREATE TABLE IF NOT EXISTS resource_scope_cursor (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 cursor bigint NOT NULL DEFAULT 0 CHECK(cursor >= 0),
 PRIMARY KEY(tenant_id,company_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS resource_events (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 cursor bigint NOT NULL CHECK(cursor > 0),
 actor_id uuid NOT NULL REFERENCES server_users(id),
 kind text NOT NULL,
 record_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision > 0),
 action text NOT NULL CHECK(action IN ('create','update')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,cursor),
 FOREIGN KEY(tenant_id,company_id,kind,record_id)
   REFERENCES resource_records(tenant_id,company_id,kind,id)
);
CREATE TABLE IF NOT EXISTS resource_commands (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 command_key text NOT NULL CHECK(length(command_key) BETWEEN 1 AND 160),
 request_hash char(64) NOT NULL,
 response jsonb NOT NULL,
 status integer NOT NULL CHECK(status IN (200,201)),
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(tenant_id,company_id,actor_id,command_key),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
