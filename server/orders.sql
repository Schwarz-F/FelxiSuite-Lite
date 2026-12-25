-- Draft orders only: no issued number, accounting, stock, payment or invoice.
CREATE TABLE IF NOT EXISTS order_drafts (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 id uuid NOT NULL,
 customer_id uuid NOT NULL,
 customer_kind text GENERATED ALWAYS AS ('customers'::text) STORED,
 revision bigint NOT NULL CHECK(revision>0),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND (data->>'status') IS NOT DISTINCT FROM 'draft'),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,customer_kind,customer_id)
  REFERENCES resource_records(tenant_id,company_id,kind,id)
);
CREATE TABLE IF NOT EXISTS order_draft_products (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 order_id uuid NOT NULL,
 line_no integer NOT NULL CHECK(line_no BETWEEN 1 AND 100),
 product_id uuid NOT NULL,
 product_kind text GENERATED ALWAYS AS ('products'::text) STORED,
 PRIMARY KEY(tenant_id,company_id,order_id,line_no),
 FOREIGN KEY(tenant_id,company_id,order_id)
  REFERENCES order_drafts(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,product_kind,product_id)
  REFERENCES resource_records(tenant_id,company_id,kind,id)
);
CREATE TABLE IF NOT EXISTS order_draft_cursor (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 cursor bigint NOT NULL DEFAULT 0 CHECK(cursor>=0),
 PRIMARY KEY(tenant_id,company_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS order_draft_events (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 cursor bigint NOT NULL CHECK(cursor>0),
 actor_id uuid NOT NULL REFERENCES server_users(id),
 record_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0),
 action text NOT NULL CHECK(action IN ('create','update')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,cursor),
 FOREIGN KEY(tenant_id,company_id,record_id)
  REFERENCES order_drafts(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS order_draft_commands (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 command_key text NOT NULL CHECK(length(command_key) BETWEEN 1 AND 160),
 request_hash char(64) NOT NULL,
 response jsonb NOT NULL,
 status integer NOT NULL CHECK(status IN (200,201)),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,command_key),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
