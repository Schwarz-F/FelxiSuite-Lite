-- Additive, explicit maintenance-time indexes. No business data deletion or rewrite.
-- Product-filtered inventory keyset (tenant/company remains the leading prefix).
CREATE INDEX IF NOT EXISTS inventory_balances_product_page_idx
 ON inventory_balances(tenant_id,company_id,product_id,site_id);
-- Bounded authentication cleanup's expired-window predicate and key projection.
CREATE INDEX IF NOT EXISTS auth_attempts_window_start_idx
 ON auth_attempts(window_start) INCLUDE(key);
-- Referencing-side foreign-key index for future bounded session expiry/cascade.
CREATE INDEX IF NOT EXISTS used_refresh_tokens_session_idx
 ON used_refresh_tokens(session_id);
-- Defense in depth: new journal rows must agree with their explicit movement
-- semantics. NOT VALID preserves historic rows for separate audit/validation.
DO $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='inventory_journal'::regclass
                AND conname='inventory_journal_delta_matches_action') THEN
  ALTER TABLE inventory_journal ADD CONSTRAINT inventory_journal_delta_matches_action CHECK (
   CASE action
    WHEN 'receipt' THEN on_hand_after=on_hand_before+qty AND reserved_after=reserved_before
    WHEN 'reserve' THEN on_hand_after=on_hand_before AND reserved_after=reserved_before+qty
    WHEN 'release' THEN on_hand_after=on_hand_before AND reserved_after=reserved_before-qty
    WHEN 'transfer_out' THEN on_hand_after=on_hand_before-qty AND reserved_after=reserved_before
    WHEN 'transfer_in' THEN on_hand_after=on_hand_before+qty AND reserved_after=reserved_before
    WHEN 'issue' THEN on_hand_after=on_hand_before-qty
                       AND reserved_after IN (reserved_before,reserved_before-qty)
    ELSE false
   END
  ) NOT VALID;
 END IF;
END;
$$;
