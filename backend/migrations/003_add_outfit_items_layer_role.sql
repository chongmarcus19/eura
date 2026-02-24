-- Add layer_role column to outfit_items if it doesn't exist
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'outfit_items' AND column_name = 'layer_role'
    ) THEN
        ALTER TABLE outfit_items ADD COLUMN layer_role VARCHAR(20)
            CHECK (layer_role IN (
                'under', 'base', 'mid', 'outer',
                'bottom', 'bottom_under', 'full', 'feet', 'accent'
            ));
    END IF;
END $$;
