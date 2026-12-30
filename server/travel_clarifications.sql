-- Explicit private source and separately shared internal status; no message body or acceptance.
CREATE TABLE IF NOT EXISTS travel_clarification_sources (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id), id uuid NOT NULL,
 sender_id uuid NOT NULL, sender_revision bigint NOT NULL CHECK(sender_revision>0), folder text NOT NULL CHECK(folder='INBOX'),
 validity bigint NOT NULL CHECK(validity BETWEEN 1 AND 4294967295), uid bigint NOT NULL CHECK(uid BETWEEN 1 AND 4294967295),
 display_sha256 char(64) NOT NULL CHECK(display_sha256 ~ '^[0-9a-f]{64}$'),
 target_kind text NOT NULL CHECK(target_kind IN ('travel-drafts','travel-contract-drafts')), target_id uuid NOT NULL, target_revision bigint NOT NULL CHECK(target_revision>0),
 target_sha256 char(64) NOT NULL CHECK(target_sha256 ~ '^[0-9a-f]{64}$'),
 plan_id uuid NOT NULL, plan_revision bigint NOT NULL CHECK(plan_revision>0),
 classification text NOT NULL CHECK(classification IN ('customer_message','clarification_needed','possible_acceptance')),
 proposal_sha256 char(64) NOT NULL CHECK(proposal_sha256 ~ '^[0-9a-f]{64}$'),
 operation_id uuid NOT NULL, request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,id), UNIQUE(tenant_id,company_id,actor_id,operation_id),
 UNIQUE(tenant_id,company_id,actor_id,sender_id,sender_revision,folder,validity,uid,target_kind,target_id,target_revision),
 FOREIGN KEY(tenant_id,company_id,sender_id,sender_revision) REFERENCES server_sender_accounts(tenant_id,company_id,id,revision),
 CHECK(target_kind<>'travel-drafts' OR (target_id=plan_id AND target_revision=plan_revision))
);
-- Shared relation deliberately contains no private source reference or message metadata.
CREATE TABLE IF NOT EXISTS travel_clarification_status_events (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>0),
 target_kind text NOT NULL CHECK(target_kind IN ('travel-drafts','travel-contract-drafts')), target_id uuid NOT NULL,
 target_revision bigint NOT NULL CHECK(target_revision>0), plan_id uuid NOT NULL, plan_revision bigint NOT NULL CHECK(plan_revision>0),
 status text NOT NULL CHECK(status IN ('open','clarified')), actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id,revision), UNIQUE(tenant_id,company_id,actor_id,operation_id),
 CHECK(target_kind<>'travel-drafts' OR (target_id=plan_id AND target_revision=plan_revision))
);
CREATE INDEX IF NOT EXISTS travel_clarification_plan_idx ON travel_clarification_status_events(tenant_id,company_id,plan_id,id,revision DESC);
CREATE TABLE IF NOT EXISTS travel_clarification_shares (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 private_id uuid NOT NULL, shared_id uuid NOT NULL, initial_revision bigint NOT NULL DEFAULT 1 CHECK(initial_revision=1),
 operation_id uuid NOT NULL, request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(tenant_id,company_id,actor_id,private_id), UNIQUE(tenant_id,company_id,shared_id), UNIQUE(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,actor_id,private_id) REFERENCES travel_clarification_sources(tenant_id,company_id,actor_id,id),
 FOREIGN KEY(tenant_id,company_id,shared_id,initial_revision) REFERENCES travel_clarification_status_events(tenant_id,company_id,id,revision) DEFERRABLE INITIALLY DEFERRED
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['travel_clarification_sources','travel_clarification_shares','travel_clarification_status_events'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_travel_clarification ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_travel_clarification BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
  IF tab='travel_clarification_status_events' THEN
   EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true) AND actor_id::text=current_setting(''sortware.clarification_actor'',true))',tab);
  ELSE
   EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true) AND actor_id::text=current_setting(''sortware.mail_draft_actor'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true) AND actor_id::text=current_setting(''sortware.mail_draft_actor'',true))',tab);
  END IF;
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_travel_clarification_status() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prev travel_clarification_status_events%ROWTYPE;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO prev FROM travel_clarification_status_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
  IF NEW.revision<>prev.revision+1 OR NEW.status=prev.status OR
   (NEW.target_kind,NEW.target_id,NEW.target_revision,NEW.plan_id,NEW.plan_revision) IS DISTINCT FROM
   (prev.target_kind,prev.target_id,prev.target_revision,prev.plan_id,prev.plan_revision) THEN
   RAISE EXCEPTION 'Invalid clarification status transition' USING ERRCODE='23514';
  END IF;
 ELSE
  IF NEW.revision<>1 OR NEW.status<>'open' OR NOT EXISTS(
   SELECT 1 FROM travel_clarification_shares sh JOIN travel_clarification_sources s
   ON (s.tenant_id,s.company_id,s.actor_id,s.id)=(sh.tenant_id,sh.company_id,sh.actor_id,sh.private_id)
   WHERE (sh.tenant_id,sh.company_id,sh.shared_id,sh.actor_id,sh.operation_id)=(NEW.tenant_id,NEW.company_id,NEW.id,NEW.actor_id,NEW.operation_id)
   AND (s.target_kind,s.target_id,s.target_revision,s.plan_id,s.plan_revision)=(NEW.target_kind,NEW.target_id,NEW.target_revision,NEW.plan_id,NEW.plan_revision)
  ) THEN RAISE EXCEPTION 'Explicit private share required' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_travel_clarification_status_insert ON travel_clarification_status_events;
CREATE TRIGGER guard_travel_clarification_status_insert BEFORE INSERT ON travel_clarification_status_events FOR EACH ROW EXECUTE FUNCTION guard_travel_clarification_status();
