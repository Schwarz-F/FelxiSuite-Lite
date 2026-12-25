-- Additives Pilot-Schema; getrennt von lokalen SQLite-Profilen.
CREATE TABLE IF NOT EXISTS server_schema (
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 version integer NOT NULL CHECK (version = 1)
);
INSERT INTO server_schema(singleton, version) VALUES (true,1) ON CONFLICT DO NOTHING;
-- Additive schema components are tracked independently of the legacy core
-- schema version; the API never silently migrates on startup.
CREATE TABLE IF NOT EXISTS server_schema_revisions (
 component text NOT NULL CHECK(component ~ '^[a-z0-9_]+[.]sql$'),
 sha256 char(64) NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 installed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(component,sha256)
);
CREATE TABLE IF NOT EXISTS server_schema_components (
 component text PRIMARY KEY,
 sha256 char(64) NOT NULL,
 installed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(component,sha256) REFERENCES server_schema_revisions(component,sha256)
);

CREATE TABLE IF NOT EXISTS tenants (
 id uuid PRIMARY KEY,
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 160)
);
CREATE TABLE IF NOT EXISTS companies (
 id uuid PRIMARY KEY,
 tenant_id uuid NOT NULL REFERENCES tenants(id),
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 160),
 UNIQUE (tenant_id,id)
);
CREATE TABLE IF NOT EXISTS server_users (
 id uuid PRIMARY KEY,
 username text NOT NULL UNIQUE CHECK(length(username) BETWEEN 1 AND 160),
 display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 160),
 password_hash text NOT NULL,
 enabled boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS memberships (
 user_id uuid NOT NULL REFERENCES server_users(id),
 tenant_id uuid NOT NULL,
 company_id uuid NOT NULL,
 role text NOT NULL CHECK(role IN ('owner','admin','editor','viewer')),
 PRIMARY KEY(user_id,company_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS auth_sessions (
 id uuid PRIMARY KEY,
 user_id uuid NOT NULL REFERENCES server_users(id),
 tenant_id uuid,
 company_id uuid,
 access_digest bytea NOT NULL UNIQUE,
 refresh_digest bytea NOT NULL UNIQUE,
 created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL,
 access_expires_at timestamptz NOT NULL,
 refresh_expires_at timestamptz NOT NULL,
 revoked_at timestamptz,
 CHECK((tenant_id IS NULL) = (company_id IS NULL)),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE INDEX IF NOT EXISTS auth_sessions_user_idx ON auth_sessions(user_id);
CREATE TABLE IF NOT EXISTS used_refresh_tokens (
 digest bytea PRIMARY KEY,
 session_id uuid NOT NULL REFERENCES auth_sessions(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS auth_attempts (
 key bytea PRIMARY KEY,
 window_start timestamptz NOT NULL,
 attempts integer NOT NULL CHECK(attempts >= 0)
);

