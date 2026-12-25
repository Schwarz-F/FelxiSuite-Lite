-- OIDC-Mapping nur vorbereiteter Admin-Pfad; kein API-Login.
CREATE TABLE IF NOT EXISTS federated_identities(
 issuer text NOT NULL CHECK(length(issuer) BETWEEN 1 AND 2048),
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 255),
 user_id uuid NOT NULL REFERENCES server_users(id),
 PRIMARY KEY(issuer,subject)
);
