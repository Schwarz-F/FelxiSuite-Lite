-- Closed technical receipt/stock snapshot. No sale, invoice, fiscal number or money movement.
CREATE TABLE IF NOT EXISTS cash_sale_preparations(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, checkout_operation_id uuid NOT NULL CHECK(checkout_operation_id<>operation_id),
 proposal_sha256 char(64) NOT NULL CHECK(proposal_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 receipt_sha256 char(64) NOT NULL CHECK(receipt_sha256 ~ '^[0-9a-f]{64}$'),
 preparation_sha256 char(64) NOT NULL CHECK(preparation_sha256 ~ '^[0-9a-f]{64}$'),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object' AND octet_length(payload::text)<=4000000),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,operation_id), UNIQUE(tenant_id,company_id,checkout_operation_id),
 FOREIGN KEY(tenant_id,company_id,checkout_operation_id,actor_id)
   REFERENCES cash_checkout_candidates(tenant_id,company_id,operation_id,actor_id),
 CHECK(COALESCE(payload->'technical_candidate'='true'::jsonb AND payload->'unbooked'='true'::jsonb
   AND payload->>'tenant_id'=tenant_id::text AND payload->>'company_id'=company_id::text AND payload->>'actor_id'=actor_id::text
   AND payload->>'operation_id'=operation_id::text AND payload->>'checkout_operation_id'=checkout_operation_id::text
   AND payload->>'proposal_sha256'=proposal_sha256 AND payload->>'receipt_sha256'=receipt_sha256
   AND payload->>'preparation_sha256'=preparation_sha256 AND jsonb_typeof(payload->'stock')='array'
   AND payload->'receipt'->'technical_candidate'='true'::jsonb AND payload->'receipt'->'unbooked'='true'::jsonb
   AND payload->'receipt'->'not_a_fiscal_document'='true'::jsonb,false))
);
ALTER TABLE cash_sale_preparations ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON cash_sale_preparations;
CREATE POLICY sortware_scope ON cash_sale_preparations FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.cash_checkout_actor',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true) AND actor_id::text=current_setting('sortware.cash_checkout_actor',true));
REVOKE ALL ON cash_sale_preparations FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_cash_sale_preparation ON cash_sale_preparations;
CREATE TRIGGER immutable_cash_sale_preparation BEFORE UPDATE OR DELETE ON cash_sale_preparations FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
DROP TRIGGER IF EXISTS immutable_cash_sale_preparation_truncate ON cash_sale_preparations;
CREATE TRIGGER immutable_cash_sale_preparation_truncate BEFORE TRUNCATE ON cash_sale_preparations FOR EACH STATEMENT EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION guard_cash_sale_preparation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE checkout cash_checkout_candidates%ROWTYPE; cart cash_cart_draft_versions%ROWTYPE;
 cash_head cash_candidate_events%ROWTYPE; site uuid; stock_row jsonb; product uuid;
 balance inventory_balances%ROWTYPE; rev bigint; qty bigint; movement bigint; reservation numeric; expected bigint;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 PERFORM pg_advisory_xact_lock(hashtextextended('sortware.inventory:'||NEW.tenant_id::text||':'||NEW.company_id::text,0));
 SELECT * INTO checkout FROM cash_checkout_candidates WHERE (tenant_id,company_id,operation_id,actor_id)=(NEW.tenant_id,NEW.company_id,NEW.checkout_operation_id,NEW.actor_id);
 SELECT * INTO cart FROM cash_cart_draft_versions WHERE (tenant_id,company_id,actor_id)=(NEW.tenant_id,NEW.company_id,NEW.actor_id) ORDER BY revision DESC LIMIT 1;
 SELECT * INTO cash_head FROM cash_candidate_events WHERE (tenant_id,company_id,register_id)=(NEW.tenant_id,NEW.company_id,checkout.register_id) ORDER BY revision DESC LIMIT 1;
 SELECT r.site_id INTO site FROM cash_candidate_registers r JOIN inventory_sites s ON (r.tenant_id,r.company_id,r.site_id)=(s.tenant_id,s.company_id,s.id)
  WHERE (r.tenant_id,r.company_id,r.id)=(NEW.tenant_id,NEW.company_id,checkout.register_id) AND s.active FOR SHARE OF r,s;
 IF checkout.operation_id IS NULL OR checkout.proposal_sha256 IS DISTINCT FROM NEW.proposal_sha256 OR checkout.request_sha256 IS DISTINCT FROM NEW.request_sha256
    OR cart.revision IS DISTINCT FROM checkout.cart_revision OR cash_head.revision IS DISTINCT FROM checkout.register_revision
    OR cash_head.event_sha256 IS DISTINCT FROM checkout.register_event_sha256 OR cash_head.payload->'state'->'open' IS DISTINCT FROM 'true'::jsonb
    OR site::text IS DISTINCT FROM checkout.payload->>'site_id'
    OR NEW.payload->>'cart_revision' IS DISTINCT FROM checkout.cart_revision::text
    OR NEW.payload->>'cart_sha256' IS DISTINCT FROM checkout.cart_sha256
    OR NEW.payload->>'register_id' IS DISTINCT FROM checkout.register_id::text
    OR NEW.payload->>'register_revision' IS DISTINCT FROM checkout.register_revision::text
    OR NEW.payload->>'register_event_sha256' IS DISTINCT FROM checkout.register_event_sha256
    OR NEW.payload->'receipt'->'cart' IS DISTINCT FROM cart.data
    OR NEW.payload->'receipt'->'tenders' IS DISTINCT FROM checkout.payload->'tenders'
    OR NEW.payload->'receipt'->'tender_totals' IS DISTINCT FROM checkout.payload->'totals'
    OR NEW.payload->'receipt'->>'tenant_id' IS DISTINCT FROM NEW.tenant_id::text
    OR NEW.payload->'receipt'->>'company_id' IS DISTINCT FROM NEW.company_id::text
    OR NEW.payload->'receipt'->>'actor_id' IS DISTINCT FROM NEW.actor_id::text
    OR NEW.payload->'receipt'->>'register_id' IS DISTINCT FROM checkout.register_id::text
    OR NEW.payload->'receipt'->>'site_id' IS DISTINCT FROM site::text
    OR NEW.payload->'receipt'->>'shift_id' IS DISTINCT FROM cash_head.payload->'state'->>'shift_id'
    OR NEW.payload->'receipt'->>'currency' IS DISTINCT FROM 'EUR' THEN
   RAISE EXCEPTION 'Stale or mismatched technical sale source' USING ERRCODE='23514';
 END IF;
 SELECT count(DISTINCT value->>'product_id') INTO expected FROM jsonb_array_elements(cart.data->'lines');
 IF expected=0 OR expected<>jsonb_array_length(NEW.payload->'stock') OR expected<>(SELECT count(DISTINCT value->>'product_id') FROM jsonb_array_elements(NEW.payload->'stock')) THEN
   RAISE EXCEPTION 'Incomplete technical stock snapshot' USING ERRCODE='23514';
 END IF;
 FOR stock_row IN SELECT value FROM jsonb_array_elements(NEW.payload->'stock') ORDER BY value->>'product_id' LOOP
   product:=(stock_row->>'product_id')::uuid;
   SELECT revision INTO rev FROM resource_records WHERE (tenant_id,company_id,kind,id)=(NEW.tenant_id,NEW.company_id,'products',product) FOR SHARE;
   SELECT * INTO balance FROM inventory_balances WHERE (tenant_id,company_id,site_id,product_id)=(NEW.tenant_id,NEW.company_id,site,product) FOR SHARE;
   SELECT coalesce(sum(remaining),0) INTO reservation FROM inventory_reservations WHERE (tenant_id,company_id,site_id,product_id)=(NEW.tenant_id,NEW.company_id,site,product);
   SELECT count(*) INTO movement FROM inventory_journal WHERE (tenant_id,company_id,site_id,product_id)=(NEW.tenant_id,NEW.company_id,site,product);
   SELECT sum((value->>'quantity')::bigint)*1000 INTO qty FROM jsonb_array_elements(cart.data->'lines') WHERE value->>'product_id'=product::text;
   IF rev IS NULL OR balance.product_id IS NULL OR qty IS NULL OR qty<=0 OR balance.reserved IS DISTINCT FROM reservation
      OR balance.on_hand-balance.reserved<qty::numeric/1000
      OR EXISTS(SELECT 1 FROM jsonb_array_elements(cart.data->'lines') WHERE value->>'product_id'=product::text AND value->>'product_revision' IS DISTINCT FROM rev::text)
      OR stock_row IS DISTINCT FROM jsonb_build_object(
        'site_id',site::text,'product_id',product::text,'product_revision',rev,
        'on_hand_milliunits',(balance.on_hand*1000)::bigint,'reserved_milliunits',(balance.reserved*1000)::bigint,
        'movement_revision',movement,'proposed_issue_milliunits',qty,'proposed_on_hand_after_milliunits',(balance.on_hand*1000)::bigint-qty) THEN
     RAISE EXCEPTION 'Stale or insufficient technical stock' USING ERRCODE='23514';
   END IF;
 END LOOP;
 -- Card evidence must already exist and match the original tender plan.
 IF (SELECT count(*) FROM cash_checkout_candidate_evidence WHERE (tenant_id,company_id,operation_id,actor_id)=(NEW.tenant_id,NEW.company_id,NEW.checkout_operation_id,NEW.actor_id))
    <> (SELECT count(*) FROM jsonb_array_elements(checkout.payload->'tenders') WHERE value->>'kind'='card') THEN
   RAISE EXCEPTION 'Incomplete synthetic evidence' USING ERRCODE='23514';
 END IF;
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_cash_sale_snapshot ON cash_sale_preparations;
CREATE TRIGGER guard_cash_sale_snapshot BEFORE INSERT ON cash_sale_preparations FOR EACH ROW EXECUTE FUNCTION guard_cash_sale_preparation();
