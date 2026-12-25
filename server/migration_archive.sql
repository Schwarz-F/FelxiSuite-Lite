-- Only explicit manual migration administers these tables; no API runtime grant.
CREATE TABLE IF NOT EXISTS profile_archives (
 id uuid PRIMARY KEY,
 manifest jsonb NOT NULL CHECK(jsonb_typeof(manifest)='object'),
 manifest_sha256 char(64) NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS profile_archive_entries (
 archive_id uuid NOT NULL REFERENCES profile_archives(id),
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 4096),
 size_bytes bigint NOT NULL CHECK(size_bytes>=0),
 sha256 char(64) NOT NULL,
 row_count bigint NOT NULL CHECK(row_count>=0),
 PRIMARY KEY(archive_id,name)
);
CREATE TABLE IF NOT EXISTS profile_archive_chunks (
 archive_id uuid NOT NULL,
 name text NOT NULL,
 ordinal bigint NOT NULL CHECK(ordinal>=0),
 content bytea NOT NULL CHECK(octet_length(content) BETWEEN 1 AND 1048576),
 PRIMARY KEY(archive_id,name,ordinal),
 FOREIGN KEY(archive_id,name) REFERENCES profile_archive_entries(archive_id,name)
);
REVOKE ALL ON profile_archives,profile_archive_entries,profile_archive_chunks FROM PUBLIC;

-- Accidental administrative mutation protection. Schema owner remains trusted
-- and may deliberately drop the staging schema after the review is complete.
CREATE OR REPLACE FUNCTION profile_archive_read_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Staged profile archive is read-only' USING ERRCODE = '55000';
END;
$$;
REVOKE ALL ON FUNCTION profile_archive_read_only() FROM PUBLIC;
CREATE OR REPLACE TRIGGER profile_archive_no_mutation
    BEFORE UPDATE OR DELETE OR TRUNCATE ON profile_archives
    FOR EACH STATEMENT EXECUTE FUNCTION profile_archive_read_only();
CREATE OR REPLACE TRIGGER profile_archive_no_mutation
    BEFORE UPDATE OR DELETE OR TRUNCATE ON profile_archive_entries
    FOR EACH STATEMENT EXECUTE FUNCTION profile_archive_read_only();
CREATE OR REPLACE TRIGGER profile_archive_no_mutation
    BEFORE UPDATE OR DELETE OR TRUNCATE ON profile_archive_chunks
    FOR EACH STATEMENT EXECUTE FUNCTION profile_archive_read_only();
