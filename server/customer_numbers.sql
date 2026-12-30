-- Customer identity numbers survive deletion and old archived references.
CREATE TABLE IF NOT EXISTS customer_number_reservations (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL,
 number text NOT NULL CHECK(length(number) BETWEEN 1 AND 160 AND btrim(number)=number AND number !~ '[[:cntrl:]]'),
 number_key text GENERATED ALWAYS AS (lower(number)) STORED,
 source text NOT NULL CHECK(source IN ('record','history')),
 record_id uuid,
 PRIMARY KEY(tenant_id,company_id,number_key),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id),
 CHECK((source='record')=(record_id IS NOT NULL))
);
ALTER TABLE customer_number_reservations ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON customer_number_reservations;
CREATE POLICY sortware_scope ON customer_number_reservations FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON customer_number_reservations FROM PUBLIC;
CREATE TABLE IF NOT EXISTS customer_number_history_state (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, profile_id uuid NOT NULL REFERENCES full_profiles(id),
 completed boolean NOT NULL DEFAULT false,
 PRIMARY KEY(tenant_id,company_id,profile_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
ALTER TABLE customer_number_history_state ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON customer_number_history_state;
CREATE POLICY sortware_scope ON customer_number_history_state FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON customer_number_history_state FROM PUBLIC;
CREATE OR REPLACE FUNCTION reserve_customer_record_number() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' THEN
   IF (OLD.kind='customers' OR NEW.kind='customers') AND
      ((OLD.tenant_id,OLD.company_id,OLD.kind,OLD.id,OLD.business_number) IS DISTINCT FROM
       (NEW.tenant_id,NEW.company_id,NEW.kind,NEW.id,NEW.business_number)
       OR NEW.data->>'kundennr' IS DISTINCT FROM NEW.business_number) THEN
     RAISE EXCEPTION 'Customer identity is immutable' USING ERRCODE='23514';
   END IF;
 ELSIF NEW.kind='customers' THEN
   IF NEW.data->>'kundennr' IS DISTINCT FROM NEW.business_number THEN
     RAISE EXCEPTION 'Customer number mismatch' USING ERRCODE='23514';
   END IF;
   PERFORM pg_advisory_xact_lock(hashtextextended('sortware.customer-number:'||NEW.tenant_id::text||':'||NEW.company_id::text,0));
   IF EXISTS(SELECT 1 FROM customer_number_history_state WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND NOT completed) THEN
     RAISE EXCEPTION 'Historical customer number reservation pending' USING ERRCODE='23514';
   END IF;
   IF NEW.business_number ~* '^K-[0-9]+$' THEN
     IF EXISTS(SELECT 1 FROM customer_number_reservations WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id
        AND CASE WHEN number ~* '^K-[0-9]+$' THEN substring(number from 3)::numeric=substring(NEW.business_number from 3)::numeric ELSE false END) THEN
       RAISE EXCEPTION 'Customer number already reserved' USING ERRCODE='23505';
     END IF;
   END IF;
   INSERT INTO customer_number_reservations(tenant_id,company_id,number,source,record_id)
     VALUES(NEW.tenant_id,NEW.company_id,NEW.business_number,'record',NEW.id);
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS reserve_customer_record_number ON resource_records;
CREATE TRIGGER reserve_customer_record_number BEFORE INSERT OR UPDATE ON resource_records
 FOR EACH ROW EXECUTE FUNCTION reserve_customer_record_number();
CREATE OR REPLACE FUNCTION protect_customer_number_reservation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Customer number reservation is immutable' USING ERRCODE='23514';
END $$;
DROP TRIGGER IF EXISTS protect_customer_number_reservation ON customer_number_reservations;
CREATE TRIGGER protect_customer_number_reservation BEFORE UPDATE OR DELETE ON customer_number_reservations
 FOR EACH ROW EXECUTE FUNCTION protect_customer_number_reservation();
DROP TRIGGER IF EXISTS protect_customer_number_truncate ON customer_number_reservations;
CREATE TRIGGER protect_customer_number_truncate BEFORE TRUNCATE ON customer_number_reservations
 FOR EACH STATEMENT EXECUTE FUNCTION protect_customer_number_reservation();

INSERT INTO customer_number_reservations(tenant_id,company_id,number,source,record_id)
 SELECT tenant_id,company_id,business_number,'record',id FROM resource_records WHERE kind='customers'
 ON CONFLICT DO NOTHING;

-- Administrative-only projection of already verified/bridged profile data.
-- Unknown origin within a profile blocks a number conservatively in its
-- verified mapped companies; it is NEVER assigned to a customer.
CREATE OR REPLACE FUNCTION reserve_profile_customer_numbers(profile uuid) RETURNS void LANGUAGE plpgsql AS $$
DECLARE bridge record;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM full_company_scope_map WHERE profile_id=profile) THEN
   RAISE EXCEPTION 'No verified company bridge for profile' USING ERRCODE='23514';
 END IF;
 FOR bridge IN SELECT tenant_id,server_company_id,source_company_id
   FROM full_company_scope_map WHERE profile_id=profile ORDER BY tenant_id,server_company_id
 LOOP
   PERFORM pg_advisory_xact_lock(hashtextextended('sortware.customer-number:'||bridge.tenant_id::text||':'||bridge.server_company_id::text,0));
   INSERT INTO customer_number_reservations(tenant_id,company_id,number,source)
    SELECT bridge.tenant_id,bridge.server_company_id,btrim(n),'history' FROM (
     SELECT customer_number AS n FROM full_customers WHERE profile_id=profile
       AND (scope_kind<>'assigned' OR scope_company_id=bridge.source_company_id)
     UNION ALL SELECT payload_json->>'firma_kundennr' FROM full_contacts WHERE profile_id=profile
       AND (scope_kind<>'assigned' OR scope_company_id=bridge.source_company_id)
     UNION ALL SELECT customer_ref FROM full_documents WHERE profile_id=profile AND source='belege' AND section='belege'
       AND (scope_kind<>'assigned' OR scope_company_id=bridge.source_company_id)
     UNION ALL SELECT payload_json->'empfaenger'->>'kundennr' FROM full_documents WHERE profile_id=profile AND source='belege' AND section='belege'
       AND (scope_kind<>'assigned' OR scope_company_id=bridge.source_company_id)
     UNION ALL SELECT payload_json->>'kundennr' FROM full_documents WHERE profile_id=profile AND source='belege' AND section='belege'
       AND (scope_kind<>'assigned' OR scope_company_id=bridge.source_company_id)
     UNION ALL SELECT value #>> '{}' FROM full_data_documents d,
       LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(d.config_json)='array' THEN d.config_json ELSE '[]'::jsonb END) value
       WHERE d.profile_id=profile AND d.path='kunden_nummern_reserviert' AND jsonb_typeof(value) IN ('string','number')
    ) refs WHERE n IS NOT NULL AND length(btrim(n)) BETWEEN 1 AND 160 AND btrim(n) !~ '[[:cntrl:]]'
    ON CONFLICT DO NOTHING;
   INSERT INTO customer_number_history_state(tenant_id,company_id,profile_id,completed)
    VALUES(bridge.tenant_id,bridge.server_company_id,profile,true)
    ON CONFLICT(tenant_id,company_id,profile_id) DO UPDATE SET completed=true;
 END LOOP;
END $$;
REVOKE ALL ON FUNCTION reserve_profile_customer_numbers(uuid) FROM PUBLIC;
-- Existing imported profiles are not silently reprojected by schema install.
-- Block new numbers for their mapped firms until an explicit owner-side
-- reserve_profile_customer_numbers(profile_id) succeeds.
INSERT INTO customer_number_history_state(tenant_id,company_id,profile_id)
 SELECT tenant_id,server_company_id,profile_id FROM full_company_scope_map
 ON CONFLICT DO NOTHING;
