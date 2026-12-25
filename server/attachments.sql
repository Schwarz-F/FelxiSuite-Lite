-- Small draft attachment pilot: opaque bytes, no filesystem paths/official output.
CREATE TABLE IF NOT EXISTS draft_attachment_blobs (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 size integer NOT NULL CHECK(size BETWEEN 1 AND 4194304),
 content bytea NOT NULL CHECK(octet_length(content)=size),
 PRIMARY KEY(tenant_id,company_id,sha256),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS draft_attachments (
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 order_id uuid NOT NULL,
 id uuid NOT NULL,
 filename text NOT NULL CHECK(length(filename) BETWEEN 1 AND 180 AND octet_length(filename)<=240),
 sha256 text NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 attached_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,order_id,id),
 UNIQUE(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,order_id)
   REFERENCES order_drafts(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,sha256)
   REFERENCES draft_attachment_blobs(tenant_id,company_id,sha256)
);
