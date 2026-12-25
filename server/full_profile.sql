-- Full logical V11 server persistence. No runtime API grant or automatic activation.
-- Source table IDs are local to profile_id; every FK includes that namespace.
-- Canonical JSONB retains custom/configurable fields; typed/indexed fields retain
-- existing relational projections. Legacy raw links are not authorization facts.
CREATE TABLE IF NOT EXISTS full_profiles (
    id uuid PRIMARY KEY,
    manifest_sha256 char(64) NOT NULL CHECK(manifest_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS full_meta (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    name text NOT NULL,
    value text NOT NULL,
    PRIMARY KEY (profile_id, name)
);

CREATE TABLE IF NOT EXISTS full_data_documents (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    path text NOT NULL,
    updated_utc text NOT NULL,
    config_json jsonb NOT NULL,
    PRIMARY KEY (profile_id, path),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS full_collection_sections (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    source text NOT NULL,
    section text NOT NULL,
    domain text NOT NULL,
    PRIMARY KEY (profile_id, source, section),
    FOREIGN KEY(profile_id,source) REFERENCES full_data_documents(profile_id,path),
    UNIQUE(profile_id,source,section,domain),
    CHECK (domain IN ('companies', 'customers', 'suppliers', 'employees', 'products', 'documents', 'vouchers', 'purchase_orders', 'cash_groups', 'contacts', 'custom_records'))
);

CREATE TABLE IF NOT EXISTS full_companies (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    tax_id text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('companies'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal),
    CHECK (scope_kind='assigned' AND scope_company_id=id)
);

CREATE TABLE IF NOT EXISTS full_customers (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    customer_number text,
    email text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('customers'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_suppliers (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    supplier_number text,
    email text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('suppliers'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_employees (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    employee_number text,
    email text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('employees'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_products (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    sku text,
    sales_price_cents bigint,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('products'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_documents (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    customer_id bigint,
    company_id bigint,
    total_cents bigint,
    paid_cents bigint,
    due_date_iso text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('documents'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal),
    FOREIGN KEY(profile_id,customer_id) REFERENCES full_customers(profile_id,id),
    FOREIGN KEY(profile_id,company_id) REFERENCES full_companies(profile_id,id)
);

CREATE TABLE IF NOT EXISTS full_vouchers (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    voucher_code text,
    voucher_value_cents bigint,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('vouchers'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_purchase_orders (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    supplier_id bigint,
    order_number text,
    supplier_reference text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('purchase_orders'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal),
    FOREIGN KEY(profile_id,supplier_id) REFERENCES full_suppliers(profile_id,id)
);

CREATE TABLE IF NOT EXISTS full_cash_groups (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    group_name text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('cash_groups'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_contacts (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    email text,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('contacts'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_custom_records (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    scope_kind text NOT NULL CHECK(scope_kind IN ('assigned','shared','unresolved')),
    scope_company_id bigint,
    revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
    id bigint NOT NULL,
    source text NOT NULL,
    section text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    stable_id text,
    display_name text NOT NULL,
    display_name_folded text NOT NULL,
    reference text,
    reference_folded text,
    record_type text,
    document_number text,
    document_date_iso text,
    status text,
    company_ref text,
    customer_ref text,
    content_sha256 char(64) NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json jsonb NOT NULL,
    PRIMARY KEY (profile_id, id),
    CHECK ((scope_kind='assigned') = (scope_company_id IS NOT NULL)),
    collection_domain text GENERATED ALWAYS AS ('custom_records'::text) STORED,
    FOREIGN KEY(profile_id,source,section,collection_domain) REFERENCES full_collection_sections(profile_id,source,section,domain),
    UNIQUE(profile_id,source,section,ordinal)
);

CREATE TABLE IF NOT EXISTS full_document_lines (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    record_id bigint NOT NULL,
    source_field text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    product_reference text,
    description text,
    quantity text,
    unit_price_cents bigint,
    line_total_cents bigint,
    quantity_numeric numeric GENERATED ALWAYS AS (CASE WHEN length(quantity)<=100 AND quantity ~ '^-?[0-9]+(\.[0-9]+)?$' THEN quantity::numeric END) STORED,
    PRIMARY KEY (profile_id, record_id, source_field, ordinal),
    FOREIGN KEY(profile_id,record_id) REFERENCES full_documents(profile_id,id)
);

CREATE TABLE IF NOT EXISTS full_purchase_order_lines (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    record_id bigint NOT NULL,
    source_field text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    product_reference text,
    description text,
    quantity text,
    unit_price_cents bigint,
    line_total_cents bigint,
    quantity_numeric numeric GENERATED ALWAYS AS (CASE WHEN length(quantity)<=100 AND quantity ~ '^-?[0-9]+(\.[0-9]+)?$' THEN quantity::numeric END) STORED,
    PRIMARY KEY (profile_id, record_id, source_field, ordinal),
    FOREIGN KEY(profile_id,record_id) REFERENCES full_purchase_orders(profile_id,id)
);

CREATE TABLE IF NOT EXISTS full_document_payments (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    record_id bigint NOT NULL,
    source_field text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    method text,
    amount_cents bigint,
    payment_reference text,
    PRIMARY KEY (profile_id, record_id, source_field, ordinal),
    FOREIGN KEY(profile_id,record_id) REFERENCES full_documents(profile_id,id)
);

CREATE TABLE IF NOT EXISTS full_config_projection_meta (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    source text NOT NULL,
    section text NOT NULL,
    PRIMARY KEY (profile_id, source, section),
    FOREIGN KEY(profile_id,source) REFERENCES full_data_documents(profile_id,path)
);

CREATE TABLE IF NOT EXISTS full_cash_ledger_entries (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    source text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    register_number text,
    timestamp text,
    movement_type text,
    amount_cents bigint,
    balance_cents bigint,
    receipt_number text,
    PRIMARY KEY (profile_id, source, ordinal),
    FOREIGN KEY(profile_id,source) REFERENCES full_data_documents(profile_id,path)
);

CREATE TABLE IF NOT EXISTS full_cash_register_closures (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    source text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    closure_number text,
    timestamp text,
    expected_cents bigint,
    actual_cents bigint,
    difference_cents bigint,
    PRIMARY KEY (profile_id, source, ordinal),
    FOREIGN KEY(profile_id,source) REFERENCES full_data_documents(profile_id,path)
);

CREATE TABLE IF NOT EXISTS full_warehouse_movements (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    source text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    timestamp text,
    movement_type text,
    product_reference text,
    quantity text,
    value_cents bigint,
    warehouse text,
    quantity_numeric numeric GENERATED ALWAYS AS (CASE WHEN length(quantity)<=100 AND quantity ~ '^-?[0-9]+(\.[0-9]+)?$' THEN quantity::numeric END) STORED,
    PRIMARY KEY (profile_id, source, ordinal),
    FOREIGN KEY(profile_id,source) REFERENCES full_data_documents(profile_id,path)
);

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_cash_groups'::regclass AND conname='full_cash_groups_scope_fk') THEN ALTER TABLE full_cash_groups ADD CONSTRAINT full_cash_groups_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_companies'::regclass AND conname='full_companies_scope_fk') THEN ALTER TABLE full_companies ADD CONSTRAINT full_companies_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_contacts'::regclass AND conname='full_contacts_scope_fk') THEN ALTER TABLE full_contacts ADD CONSTRAINT full_contacts_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_custom_records'::regclass AND conname='full_custom_records_scope_fk') THEN ALTER TABLE full_custom_records ADD CONSTRAINT full_custom_records_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_customers'::regclass AND conname='full_customers_scope_fk') THEN ALTER TABLE full_customers ADD CONSTRAINT full_customers_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_data_documents'::regclass AND conname='full_data_documents_scope_fk') THEN ALTER TABLE full_data_documents ADD CONSTRAINT full_data_documents_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_documents'::regclass AND conname='full_documents_scope_fk') THEN ALTER TABLE full_documents ADD CONSTRAINT full_documents_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_employees'::regclass AND conname='full_employees_scope_fk') THEN ALTER TABLE full_employees ADD CONSTRAINT full_employees_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_products'::regclass AND conname='full_products_scope_fk') THEN ALTER TABLE full_products ADD CONSTRAINT full_products_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_purchase_orders'::regclass AND conname='full_purchase_orders_scope_fk') THEN ALTER TABLE full_purchase_orders ADD CONSTRAINT full_purchase_orders_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_suppliers'::regclass AND conname='full_suppliers_scope_fk') THEN ALTER TABLE full_suppliers ADD CONSTRAINT full_suppliers_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='full_vouchers'::regclass AND conname='full_vouchers_scope_fk') THEN ALTER TABLE full_vouchers ADD CONSTRAINT full_vouchers_scope_fk FOREIGN KEY(profile_id,scope_company_id) REFERENCES full_companies(profile_id,id) DEFERRABLE INITIALLY DEFERRED; END IF; END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_companies_stable ON full_companies(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_companies_scope_name ON full_companies(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_companies_scope_ref ON full_companies(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_companies_scope_date ON full_companies(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_customers_stable ON full_customers(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_customers_scope_name ON full_customers(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_customers_scope_ref ON full_customers(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_customers_scope_date ON full_customers(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_suppliers_stable ON full_suppliers(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_suppliers_scope_name ON full_suppliers(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_suppliers_scope_ref ON full_suppliers(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_suppliers_scope_date ON full_suppliers(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_employees_stable ON full_employees(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_employees_scope_name ON full_employees(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_employees_scope_ref ON full_employees(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_employees_scope_date ON full_employees(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_products_stable ON full_products(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_products_scope_name ON full_products(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_products_scope_ref ON full_products(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_products_scope_date ON full_products(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_documents_stable ON full_documents(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_documents_scope_name ON full_documents(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_documents_scope_ref ON full_documents(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_documents_scope_date ON full_documents(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_vouchers_stable ON full_vouchers(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_vouchers_scope_name ON full_vouchers(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_vouchers_scope_ref ON full_vouchers(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_vouchers_scope_date ON full_vouchers(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_purchase_orders_stable ON full_purchase_orders(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_purchase_orders_scope_name ON full_purchase_orders(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_purchase_orders_scope_ref ON full_purchase_orders(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_purchase_orders_scope_date ON full_purchase_orders(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_cash_groups_stable ON full_cash_groups(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_cash_groups_scope_name ON full_cash_groups(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_cash_groups_scope_ref ON full_cash_groups(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_cash_groups_scope_date ON full_cash_groups(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_contacts_stable ON full_contacts(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_contacts_scope_name ON full_contacts(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_contacts_scope_ref ON full_contacts(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_contacts_scope_date ON full_contacts(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ix_full_custom_records_stable ON full_custom_records(profile_id,source,section,stable_id) WHERE stable_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_custom_records_scope_name ON full_custom_records(profile_id,scope_kind,scope_company_id,display_name_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_custom_records_scope_ref ON full_custom_records(profile_id,scope_kind,scope_company_id,reference_folded,id);

CREATE INDEX IF NOT EXISTS ix_full_custom_records_scope_date ON full_custom_records(profile_id,scope_kind,scope_company_id,document_date_iso,id) WHERE document_date_iso IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_documents_customer_id ON full_documents(profile_id,customer_id) WHERE customer_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_documents_company_id ON full_documents(profile_id,company_id) WHERE company_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_documents_document_number ON full_documents(profile_id,document_number) WHERE document_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_documents_due_date_iso ON full_documents(profile_id,due_date_iso) WHERE due_date_iso IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_purchase_orders_supplier_id ON full_purchase_orders(profile_id,supplier_id) WHERE supplier_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_purchase_orders_order_number ON full_purchase_orders(profile_id,order_number) WHERE order_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_document_lines_product_reference ON full_document_lines(profile_id,product_reference) WHERE product_reference IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_purchase_order_lines_product_reference ON full_purchase_order_lines(profile_id,product_reference) WHERE product_reference IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_document_payments_method ON full_document_payments(profile_id,method) WHERE method IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_cash_ledger_entries_receipt_number ON full_cash_ledger_entries(profile_id,receipt_number) WHERE receipt_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_cash_ledger_entries_timestamp ON full_cash_ledger_entries(profile_id,timestamp) WHERE timestamp IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_cash_ledger_entries_register_number ON full_cash_ledger_entries(profile_id,register_number) WHERE register_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_cash_register_closures_timestamp ON full_cash_register_closures(profile_id,timestamp) WHERE timestamp IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_cash_register_closures_closure_number ON full_cash_register_closures(profile_id,closure_number) WHERE closure_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_warehouse_movements_product_reference ON full_warehouse_movements(profile_id,product_reference) WHERE product_reference IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_warehouse_movements_timestamp ON full_warehouse_movements(profile_id,timestamp) WHERE timestamp IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_warehouse_movements_warehouse ON full_warehouse_movements(profile_id,warehouse) WHERE warehouse IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_customers_customer_number ON full_customers(profile_id,customer_number) WHERE customer_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_customers_email ON full_customers(profile_id,email) WHERE email IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_suppliers_supplier_number ON full_suppliers(profile_id,supplier_number) WHERE supplier_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_suppliers_email ON full_suppliers(profile_id,email) WHERE email IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_employees_employee_number ON full_employees(profile_id,employee_number) WHERE employee_number IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_employees_email ON full_employees(profile_id,email) WHERE email IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_products_sku ON full_products(profile_id,sku) WHERE sku IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_contacts_email ON full_contacts(profile_id,email) WHERE email IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_full_vouchers_voucher_code ON full_vouchers(profile_id,voucher_code) WHERE voucher_code IS NOT NULL;

CREATE TABLE IF NOT EXISTS full_assets (
    profile_id uuid NOT NULL REFERENCES full_profiles(id),
    name text NOT NULL CHECK(length(name) BETWEEN 1 AND 4096),
    size_bytes bigint NOT NULL CHECK(size_bytes>=0),
    sha256 char(64) NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
    row_count bigint NOT NULL CHECK(row_count>=0),
    scope_kind text NOT NULL DEFAULT 'unresolved' CHECK(scope_kind='unresolved'),
    PRIMARY KEY(profile_id,name)
);
CREATE TABLE IF NOT EXISTS full_asset_chunks (
    profile_id uuid NOT NULL,
    name text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    content bytea NOT NULL CHECK(octet_length(content) BETWEEN 1 AND 1048576),
    PRIMARY KEY(profile_id,name,ordinal),
    FOREIGN KEY(profile_id,name) REFERENCES full_assets(profile_id,name)
);

REVOKE ALL ON full_profiles, full_meta, full_data_documents, full_collection_sections, full_companies, full_customers, full_suppliers, full_employees, full_products, full_documents, full_vouchers, full_purchase_orders, full_cash_groups, full_contacts, full_custom_records, full_document_lines, full_purchase_order_lines, full_document_payments, full_config_projection_meta, full_cash_ledger_entries, full_cash_register_closures, full_warehouse_movements, full_assets, full_asset_chunks FROM PUBLIC;

-- Profile/company bridge to the server's actual tenant identity. Matching
-- imported source IDs is explicit; absent/ambiguous mappings are not inserted.
CREATE TABLE IF NOT EXISTS full_profile_tenants (
    profile_id uuid PRIMARY KEY REFERENCES full_profiles(id),
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    UNIQUE(profile_id,tenant_id)
);
CREATE TABLE IF NOT EXISTS full_company_scope_map (
    profile_id uuid NOT NULL,
    source_company_id bigint NOT NULL,
    tenant_id uuid NOT NULL,
    server_company_id uuid NOT NULL,
    PRIMARY KEY(profile_id,source_company_id),
    UNIQUE(profile_id,server_company_id),
    FOREIGN KEY(profile_id,source_company_id) REFERENCES full_companies(profile_id,id),
    FOREIGN KEY(profile_id,tenant_id) REFERENCES full_profile_tenants(profile_id,tenant_id),
    FOREIGN KEY(tenant_id,server_company_id) REFERENCES companies(tenant_id,id)
);
REVOKE ALL ON full_profile_tenants, full_company_scope_map FROM PUBLIC;
