-- Additive immutability guard for retained attachment-bearing send evidence.
-- No additional table, bytes, metadata, or grants; works with the existing
-- hash-only dispatch ledger even if the new operation is later disabled.
CREATE OR REPLACE FUNCTION reject_retained_compose_attachment_mutation() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE t uuid;c uuid;a uuid;d uuid;
BEGIN
 IF TG_TABLE_NAME='mail_compose_drafts' THEN
   t:=OLD.tenant_id;c:=OLD.company_id;a:=OLD.actor_id;d:=OLD.id;
   -- Existing text-only acceptance deletes its draft; its normal revision
   -- behavior is unchanged. Only retained attachment-bearing drafts freeze.
   IF NOT EXISTS(SELECT 1 FROM mail_compose_attachments WHERE tenant_id=t AND company_id=c AND actor_id=a AND draft_id=d) THEN RETURN NEW; END IF;
 ELSIF TG_OP='INSERT' THEN
   t:=NEW.tenant_id;c:=NEW.company_id;a:=NEW.actor_id;d:=NEW.draft_id;
 ELSE
   t:=OLD.tenant_id;c:=OLD.company_id;a:=OLD.actor_id;d:=OLD.draft_id;
 END IF;
 IF TG_TABLE_NAME<>'mail_compose_drafts' THEN
   -- Serialize attachment changes with dispatch's parent-row lock.
   PERFORM 1 FROM mail_compose_drafts WHERE tenant_id=t AND company_id=c AND actor_id=a AND id=d FOR UPDATE;
 END IF;
 IF EXISTS(SELECT 1 FROM mail_compose_send_attempts x LEFT JOIN mail_compose_send_results r USING(tenant_id,company_id,actor_id,operation_id)
   WHERE x.tenant_id=t AND x.company_id=c AND x.actor_id=a AND x.draft_id=d AND COALESCE(r.state,'unknown')<>'not_sent') THEN
   RAISE EXCEPTION 'Retained attachment delivery evidence is immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END; $$;
DROP TRIGGER IF EXISTS retained_compose_attachment_guard ON mail_compose_attachments;
CREATE TRIGGER retained_compose_attachment_guard BEFORE INSERT OR DELETE ON mail_compose_attachments FOR EACH ROW EXECUTE FUNCTION reject_retained_compose_attachment_mutation();
DROP TRIGGER IF EXISTS retained_compose_draft_guard ON mail_compose_drafts;
CREATE TRIGGER retained_compose_draft_guard BEFORE UPDATE ON mail_compose_drafts FOR EACH ROW EXECUTE FUNCTION reject_retained_compose_attachment_mutation();
