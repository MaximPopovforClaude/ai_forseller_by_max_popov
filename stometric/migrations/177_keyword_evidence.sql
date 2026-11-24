ALTER TABLE wb_ad_kw_daily ADD COLUMN IF NOT EXISTS observed_fields text[];
CREATE INDEX IF NOT EXISTS card_changes_unevaluated_kw ON card_changes(account_id,detected_at)
WHERE kind IN ('ad_kw_bid','ad_kw_minus','ad_kw_status') AND NOT (new_value ? 'metrics');
