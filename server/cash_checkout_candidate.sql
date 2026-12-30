-- Closed technical POS proposal. Never a sale, payment, receipt, reserve or fiscal event.
CREATE TABLE IF NOT EXISTS cash_checkout_candidates(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, cart_revision bigint NOT NULL CHECK(cart_revision>0),
 cart_sha256 char(64) NOT NULL CHECK(cart_sha256 ~ '^[0-9a-f]{64}$'),
 register_id uuid NOT NULL, register_revision bigint NOT NULL CHECK(register_revision>0),
 register_event_sha256 char(64) NOT NULL CHECK(register_event_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 proposal_sha256 char(64) NOT NULL CHECK(proposal_sha256 ~ '^[0-9a-f]{64}$'),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 UNIQUE(tenant_id,company_id,operation_id,actor_id),
 UNIQUE(tenant_id,company_id,actor_id,cart_revision),
 UNIQUE(tenant_id,company_id,register_id,register_revision),
 FOREIGN KEY(tenant_id,company_id,actor_id,cart_revision) REFERENCES cash_cart_draft_versions(tenant_id,company_id,actor_id,revision),
 FOREIGN KEY(tenant_id,company_id,register_id,register_revision) REFERENCES cash_candidate_events(tenant_id,company_id,register_id,revision),
 CHECK(COALESCE(payload->'technical_candidate'='true'::jsonb AND payload->'unbooked'='true'::jsonb
   AND jsonb_typeof(payload->'tenders')='array' AND payload->>'tenant_id'=tenant_id::text
   AND payload->>'company_id'=company_id::text AND payload->>'actor_id'=actor_id::text
   AND payload->>'operation_id'=operation_id::text AND payload->>'cart_revision'=cart_revision::text
   AND payload->>'cart_sha256'=cart_sha256 AND payload->>'register_id'=register_id::text
   AND payload->>'register_revision'=register_revision::text AND payload->>'register_event_sha256'=register_event_sha256
   AND payload->>'proposal_sha256'=proposal_sha256,false))
);
CREATE TABLE IF NOT EXISTS cash_checkout_candidate_evidence(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL,
 operation_id uuid NOT NULL, evidence_id uuid NOT NULL, charged_cents bigint NOT NULL CHECK(charged_cents BETWEEN 1 AND 100000000000),
 PRIMARY KEY(tenant_id,company_id,evidence_id),
 FOREIGN KEY(tenant_id,company_id,operation_id,actor_id) REFERENCES cash_checkout_candidates(tenant_id,company_id,operation_id,actor_id)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['cash_checkout_candidates','cash_checkout_candidate_evidence'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true) AND actor_id::text=current_setting(''sortware.cash_checkout_actor'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true) AND actor_id::text=current_setting(''sortware.cash_checkout_actor'',true))',tab);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_cash_checkout_candidate ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_cash_checkout_candidate BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_cash_checkout_truncate ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_cash_checkout_truncate BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_cash_checkout_head() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cart_head bigint; cash_head cash_candidate_events%ROWTYPE; site uuid;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT max(revision) INTO cart_head FROM cash_cart_draft_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND actor_id=NEW.actor_id;
 SELECT * INTO cash_head FROM cash_candidate_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND register_id=NEW.register_id ORDER BY revision DESC LIMIT 1;
 SELECT r.site_id INTO site FROM cash_candidate_registers r JOIN inventory_sites s ON (r.tenant_id,r.company_id,r.site_id)=(s.tenant_id,s.company_id,s.id) WHERE r.tenant_id=NEW.tenant_id AND r.company_id=NEW.company_id AND r.id=NEW.register_id AND s.active;
 IF cart_head IS DISTINCT FROM NEW.cart_revision OR cash_head.revision IS DISTINCT FROM NEW.register_revision OR cash_head.event_sha256 IS DISTINCT FROM NEW.register_event_sha256 OR cash_head.payload->'state'->'open' IS DISTINCT FROM 'true'::jsonb OR cash_head.payload->'state'->>'shift_id' IS DISTINCT FROM NEW.payload->>'shift_id' OR site IS NULL OR site::text IS DISTINCT FROM NEW.payload->>'site_id' THEN
   RAISE EXCEPTION 'Stale technical checkout head' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_cash_checkout_candidate ON cash_checkout_candidates;
CREATE TRIGGER guard_cash_checkout_candidate BEFORE INSERT ON cash_checkout_candidates FOR EACH ROW EXECUTE FUNCTION guard_cash_checkout_head();
CREATE OR REPLACE FUNCTION guard_cash_checkout_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM cash_checkout_candidates c CROSS JOIN LATERAL jsonb_array_elements(c.payload->'tenders') AS tender(value)
   WHERE (c.tenant_id,c.company_id,c.operation_id,c.actor_id)=(NEW.tenant_id,NEW.company_id,NEW.operation_id,NEW.actor_id)
     AND tender.value->>'kind'='card' AND tender.value->>'evidence_id'=NEW.evidence_id::text AND tender.value->>'charged_cents'=NEW.charged_cents::text) THEN
   RAISE EXCEPTION 'Evidence does not match technical checkout' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_cash_checkout_candidate_evidence ON cash_checkout_candidate_evidence;
CREATE TRIGGER guard_cash_checkout_candidate_evidence BEFORE INSERT ON cash_checkout_candidate_evidence FOR EACH ROW EXECUTE FUNCTION guard_cash_checkout_evidence();
CREATE OR REPLACE FUNCTION check_cash_checkout_evidence_complete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected bigint; actual bigint;
BEGIN
 SELECT count(*) INTO expected FROM jsonb_array_elements(NEW.payload->'tenders') AS tender(value) WHERE tender.value->>'kind'='card';
 SELECT count(*) INTO actual FROM cash_checkout_candidate_evidence WHERE (tenant_id,company_id,operation_id,actor_id)=(NEW.tenant_id,NEW.company_id,NEW.operation_id,NEW.actor_id);
 IF expected<>actual THEN RAISE EXCEPTION 'Incomplete technical checkout evidence' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS complete_cash_checkout_candidate_evidence ON cash_checkout_candidates;
CREATE CONSTRAINT TRIGGER complete_cash_checkout_candidate_evidence AFTER INSERT ON cash_checkout_candidates DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_cash_checkout_evidence_complete();
