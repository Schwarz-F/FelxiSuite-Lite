-- Closed technical settlement against exclusively watermarked invoice archives.
CREATE UNIQUE INDEX IF NOT EXISTS invoice_settlement_archive_exact ON invoice_archive_candidates
 (tenant_id,company_id,id,draft_revision,snapshot_sha256,pdf_sha256);
CREATE UNIQUE INDEX IF NOT EXISTS followup_invoice_settlement_archive_exact ON followup_invoice_archive_candidates
 (tenant_id,company_id,id,draft_revision,snapshot_sha256,pdf_sha256);
CREATE TABLE IF NOT EXISTS invoice_settlement_candidate_events(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL,
 source_kind text NOT NULL CHECK(source_kind IN ('standalone','followup')),
 archive_id uuid NOT NULL, archive_revision bigint NOT NULL CHECK(archive_revision>=1),
 snapshot_sha256 char(64) NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 pdf_sha256 char(64) NOT NULL CHECK(pdf_sha256 ~ '^[0-9a-f]{64}$'),
 standalone_id uuid GENERATED ALWAYS AS (CASE WHEN source_kind='standalone' THEN archive_id END) STORED,
 followup_id uuid GENERATED ALWAYS AS (CASE WHEN source_kind='followup' THEN archive_id END) STORED,
 total_cents bigint NOT NULL CHECK(total_cents BETWEEN 0 AND 900000000000000),
 revision integer NOT NULL CHECK(revision BETWEEN 1 AND 10000),
 operation_id uuid NOT NULL CHECK(substring(operation_id::text,15,1)='4' AND substring(operation_id::text,20,1) IN ('8','9','a','b')),
 evidence_id uuid NOT NULL CHECK(substring(evidence_id::text,15,1)='4' AND substring(evidence_id::text,20,1) IN ('8','9','a','b')),
 actor_id uuid NOT NULL REFERENCES server_users(id),
 event_kind text NOT NULL CHECK(event_kind IN ('payment','reversal')),
 amount_cents bigint NOT NULL CHECK(amount_cents BETWEEN 1 AND 900000000000000),
 reversal_of uuid,
 paid_after_cents bigint NOT NULL CHECK(paid_after_cents BETWEEN 0 AND total_cents),
 technical_candidate boolean NOT NULL DEFAULT true CHECK(technical_candidate),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 prev_sha256 char(64) NOT NULL CHECK(prev_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 event_sha256 char(64) NOT NULL CHECK(event_sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(tenant_id,company_id,source_kind,archive_id,revision),
 UNIQUE(tenant_id,company_id,operation_id), UNIQUE(tenant_id,company_id,evidence_id),
 UNIQUE(tenant_id,company_id,source_kind,archive_id,operation_id),
 CHECK(operation_id<>evidence_id),
 CHECK((event_kind='payment' AND reversal_of IS NULL) OR (event_kind='reversal' AND reversal_of IS NOT NULL AND reversal_of<>operation_id)),
 FOREIGN KEY(tenant_id,company_id,standalone_id,archive_revision,snapshot_sha256,pdf_sha256)
   REFERENCES invoice_archive_candidates(tenant_id,company_id,id,draft_revision,snapshot_sha256,pdf_sha256),
 FOREIGN KEY(tenant_id,company_id,followup_id,archive_revision,snapshot_sha256,pdf_sha256)
   REFERENCES followup_invoice_archive_candidates(tenant_id,company_id,id,draft_revision,snapshot_sha256,pdf_sha256),
 FOREIGN KEY(tenant_id,company_id,source_kind,archive_id,reversal_of)
   REFERENCES invoice_settlement_candidate_events(tenant_id,company_id,source_kind,archive_id,operation_id)
);
ALTER TABLE invoice_settlement_candidate_events ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON invoice_settlement_candidate_events;
CREATE POLICY sortware_scope ON invoice_settlement_candidate_events FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON invoice_settlement_candidate_events FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_invoice_settlement_candidate ON invoice_settlement_candidate_events;
CREATE TRIGGER immutable_invoice_settlement_candidate BEFORE UPDATE OR DELETE ON invoice_settlement_candidate_events
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();

CREATE OR REPLACE FUNCTION guard_invoice_settlement_candidate() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous invoice_settlement_candidate_events%ROWTYPE; original invoice_settlement_candidate_events%ROWTYPE;
 source_snapshot jsonb; gross_text text; gross_cents numeric; prior_paid bigint:=0; expected_revision integer:=0;
 expected_prev text:=repeat('0',64); expected_paid bigint;
 reversed_sum numeric; expected_request text; expected_event text;
BEGIN
 IF current_setting('sortware.tenant_id',true) IS DISTINCT FROM NEW.tenant_id::text OR current_setting('sortware.company_id',true) IS DISTINCT FROM NEW.company_id::text THEN
   RAISE EXCEPTION 'Technical settlement scope must be established' USING ERRCODE='23514';
 END IF;
 PERFORM 1 FROM memberships m JOIN server_users u ON u.id=m.user_id
   WHERE m.tenant_id=NEW.tenant_id AND m.company_id=NEW.company_id AND m.user_id=NEW.actor_id AND m.role IN ('owner','admin') AND u.enabled FOR SHARE OF m,u;
 IF NOT FOUND THEN
    RAISE EXCEPTION 'Technical settlement actor invalid' USING ERRCODE='23514';
 END IF;
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 IF EXISTS(SELECT 1 FROM invoice_settlement_candidate_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND (operation_id=NEW.evidence_id OR evidence_id=NEW.operation_id)) THEN
   RAISE EXCEPTION 'Technical identity namespaces collide' USING ERRCODE='23514';
 END IF;
 IF EXISTS(SELECT 1 FROM document_number_allocations WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND operation_id=NEW.operation_id) THEN
   RAISE EXCEPTION 'Technical settlement cannot reuse numbering operation' USING ERRCODE='23514';
 END IF;
 IF NEW.source_kind='standalone' THEN
  SELECT snapshot INTO source_snapshot FROM invoice_archive_candidates WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.archive_id
    AND draft_revision=NEW.archive_revision AND snapshot_sha256=NEW.snapshot_sha256 AND pdf_sha256=NEW.pdf_sha256;
 ELSIF NEW.source_kind='followup' THEN
  SELECT snapshot INTO source_snapshot FROM followup_invoice_archive_candidates WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.archive_id
    AND draft_revision=NEW.archive_revision AND snapshot_sha256=NEW.snapshot_sha256 AND pdf_sha256=NEW.pdf_sha256;
 END IF;
 gross_text:=source_snapshot#>>'{record,data,totals,gross}';
 IF source_snapshot->'technical_candidate' IS DISTINCT FROM 'true'::jsonb OR gross_text IS NULL OR gross_text !~ '^[0-9]{1,14}\.[0-9]{2}$' THEN
   RAISE EXCEPTION 'Exact technical invoice archive required' USING ERRCODE='23514';
 END IF;
 gross_cents:=gross_text::numeric*100;
 IF NEW.total_cents<>gross_cents THEN RAISE EXCEPTION 'Archived total mismatch' USING ERRCODE='23514'; END IF;
 SELECT * INTO previous FROM invoice_settlement_candidate_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id
  AND source_kind=NEW.source_kind AND archive_id=NEW.archive_id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
  IF (NEW.archive_revision,NEW.snapshot_sha256,NEW.pdf_sha256,NEW.total_cents) IS DISTINCT FROM
      (previous.archive_revision,previous.snapshot_sha256,previous.pdf_sha256,previous.total_cents) THEN
    RAISE EXCEPTION 'Technical archive identity changed' USING ERRCODE='23514';
  END IF;
  expected_revision:=previous.revision; expected_prev:=previous.event_sha256; prior_paid:=previous.paid_after_cents;
 END IF;
 IF NEW.revision<>expected_revision+1 OR NEW.prev_sha256<>expected_prev THEN
   RAISE EXCEPTION 'Technical settlement revision or chain conflict' USING ERRCODE='23514';
 END IF;
 IF NEW.event_kind='payment' THEN
  expected_paid:=prior_paid+NEW.amount_cents;
 ELSIF NEW.event_kind='reversal' THEN
  SELECT * INTO original FROM invoice_settlement_candidate_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id
   AND source_kind=NEW.source_kind AND archive_id=NEW.archive_id AND operation_id=NEW.reversal_of;
  IF NOT FOUND OR original.event_kind<>'payment' THEN RAISE EXCEPTION 'Original technical payment required' USING ERRCODE='23514'; END IF;
  SELECT COALESCE(sum(amount_cents),0) INTO reversed_sum FROM invoice_settlement_candidate_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id
   AND source_kind=NEW.source_kind AND archive_id=NEW.archive_id AND reversal_of=NEW.reversal_of;
  IF reversed_sum+NEW.amount_cents>original.amount_cents THEN RAISE EXCEPTION 'Technical reversal exceeds original payment' USING ERRCODE='23514'; END IF;
  expected_paid:=prior_paid-NEW.amount_cents;
 ELSE RAISE EXCEPTION 'Unknown technical event' USING ERRCODE='23514';
 END IF;
 IF expected_paid<0 OR expected_paid>NEW.total_cents OR NEW.paid_after_cents<>expected_paid THEN
   RAISE EXCEPTION 'Technical settlement amount mismatch' USING ERRCODE='23514';
 END IF;
 expected_request:=encode(sha256(convert_to(concat_ws('|','settlement-request-v1',NEW.tenant_id,NEW.company_id,NEW.source_kind,NEW.archive_id,
   NEW.archive_revision,NEW.snapshot_sha256,NEW.pdf_sha256,NEW.total_cents,expected_revision,NEW.actor_id,NEW.operation_id,
   NEW.event_kind,NEW.amount_cents,NEW.evidence_id,COALESCE(NEW.reversal_of::text,'-')),'UTF8')),'hex');
 expected_event:=encode(sha256(convert_to(concat_ws('|','settlement-event-v1',expected_request,expected_prev,NEW.revision,
   NEW.paid_after_cents,to_char(NEW.occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')),'UTF8')),'hex');
 IF NEW.request_sha256<>expected_request OR NEW.event_sha256<>expected_event THEN
  RAISE EXCEPTION 'Technical settlement hash mismatch' USING ERRCODE='23514';
 END IF;
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_invoice_settlement_candidate ON invoice_settlement_candidate_events;
CREATE TRIGGER guard_invoice_settlement_candidate BEFORE INSERT ON invoice_settlement_candidate_events
 FOR EACH ROW EXECUTE FUNCTION guard_invoice_settlement_candidate();
