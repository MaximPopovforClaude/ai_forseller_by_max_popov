
ALTER TABLE tax_settings ADD COLUMN IF NOT EXISTS vat_mode text
    CHECK (vat_mode IN ('purchase', 'sale', 'both'));
ALTER TABLE tax_settings ADD COLUMN IF NOT EXISTS purchase_vat_rate numeric
    CHECK (purchase_vat_rate > 0 AND purchase_vat_rate <= 0.30);

