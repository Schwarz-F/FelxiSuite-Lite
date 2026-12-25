-- Unresolved private Aerion metadata; no runtime grants. Never replay journal.
CREATE TABLE IF NOT EXISTS full_mail_accounts (
 profile_id uuid NOT NULL REFERENCES full_profiles(id),
 scope_kind text NOT NULL DEFAULT 'unresolved' CHECK(scope_kind='unresolved'),
 scope text NOT NULL, id text NOT NULL, config jsonb NOT NULL,
 reauthorization_required boolean NOT NULL DEFAULT true CHECK(reauthorization_required),
 PRIMARY KEY(profile_id,scope,id),
 CHECK(scope ~ '^[0-9a-f]{64}$')
);
CREATE TABLE IF NOT EXISTS full_mail_preferences (
 profile_id uuid NOT NULL REFERENCES full_profiles(id),
 scope_kind text NOT NULL DEFAULT 'unresolved' CHECK(scope_kind='unresolved'),
 scope text NOT NULL, backend text NOT NULL, account text,
 PRIMARY KEY(profile_id,scope),
 CHECK(scope ~ '^[0-9a-f]{64}$')
);
CREATE TABLE IF NOT EXISTS full_mail_receive_preferences (
 profile_id uuid NOT NULL REFERENCES full_profiles(id),
 scope_kind text NOT NULL DEFAULT 'unresolved' CHECK(scope_kind='unresolved'),
 scope text NOT NULL, account text NOT NULL,
 PRIMARY KEY(profile_id,scope),
 CHECK(scope ~ '^[0-9a-f]{64}$')
);
CREATE TABLE IF NOT EXISTS full_mail_send_journal (
 profile_id uuid NOT NULL REFERENCES full_profiles(id),
 scope_kind text NOT NULL DEFAULT 'unresolved' CHECK(scope_kind='unresolved'),
 scope text NOT NULL, operation text NOT NULL, account text NOT NULL, digest text NOT NULL, message_id text NOT NULL, state text NOT NULL, created bigint NOT NULL,
 replay_allowed boolean NOT NULL DEFAULT false CHECK(NOT replay_allowed),
 PRIMARY KEY(profile_id,scope,operation),
 CHECK(scope ~ '^[0-9a-f]{64}$')
);
CREATE TABLE IF NOT EXISTS full_mail_links (
 profile_id uuid NOT NULL REFERENCES full_profiles(id),
 scope_kind text NOT NULL DEFAULT 'unresolved' CHECK(scope_kind='unresolved'),
 scope text NOT NULL, account text NOT NULL, folder text NOT NULL, validity bigint NOT NULL, uid bigint NOT NULL, record_id text NOT NULL,
 PRIMARY KEY(profile_id,scope,account,folder,validity,uid),
 CHECK(scope ~ '^[0-9a-f]{64}$')
);
