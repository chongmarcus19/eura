-- Migration 012: Shared brand catalog + per-user favorite brands
-- Brands are shared entities; multiple users reference the same brand rows.
-- Favorite brands bias Mart search results toward preferred brands.

CREATE TABLE IF NOT EXISTS brands (
    brand_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(100) NOT NULL UNIQUE,
    name_lower VARCHAR(100) NOT NULL UNIQUE,
    logo_url TEXT,
    category VARCHAR(50),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_brands_name_lower ON brands(name_lower);

-- Seed known brands
INSERT INTO brands (name, name_lower, category) VALUES
    ('Nike', 'nike', 'sportswear'),
    ('Adidas', 'adidas', 'sportswear'),
    ('Uniqlo', 'uniqlo', 'fast-fashion'),
    ('Levi''s', 'levi''s', 'denim'),
    ('Calvin Klein', 'calvin klein', 'contemporary'),
    ('H&M', 'h&m', 'fast-fashion'),
    ('Zara', 'zara', 'fast-fashion'),
    ('Gap', 'gap', 'casual'),
    ('Old Navy', 'old navy', 'casual'),
    ('Banana Republic', 'banana republic', 'business-casual'),
    ('J.Crew', 'j.crew', 'preppy'),
    ('Champion', 'champion', 'sportswear'),
    ('Converse', 'converse', 'footwear'),
    ('Vans', 'vans', 'streetwear'),
    ('Puma', 'puma', 'sportswear'),
    ('Reebok', 'reebok', 'sportswear'),
    ('Under Armour', 'under armour', 'sportswear'),
    ('The North Face', 'the north face', 'outdoor'),
    ('Ralph Lauren', 'ralph lauren', 'classic'),
    ('Tommy Hilfiger', 'tommy hilfiger', 'classic'),
    ('Carhartt', 'carhartt', 'workwear'),
    ('New Balance', 'new balance', 'footwear'),
    ('ASOS', 'asos', 'fast-fashion'),
    ('Shein', 'shein', 'fast-fashion'),
    ('Gucci', 'gucci', 'luxury'),
    ('Louis Vuitton', 'louis vuitton', 'luxury'),
    ('Prada', 'prada', 'luxury'),
    ('Balenciaga', 'balenciaga', 'luxury'),
    ('Acne Studios', 'acne studios', 'contemporary'),
    ('COS', 'cos', 'minimalist'),
    ('Patagonia', 'patagonia', 'outdoor'),
    ('Everlane', 'everlane', 'minimalist'),
    ('Abercrombie & Fitch', 'abercrombie & fitch', 'casual'),
    ('Mango', 'mango', 'fast-fashion'),
    ('AllSaints', 'allsaints', 'contemporary'),
    ('Theory', 'theory', 'contemporary'),
    ('Stussy', 'stussy', 'streetwear'),
    ('Supreme', 'supreme', 'streetwear'),
    ('Off-White', 'off-white', 'luxury'),
    ('Versace', 'versace', 'luxury')
ON CONFLICT (name_lower) DO NOTHING;

-- Per-user favorite brands
CREATE TABLE IF NOT EXISTS user_favorite_brands (
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    brand_id UUID NOT NULL REFERENCES brands(brand_id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, brand_id)
);

CREATE INDEX IF NOT EXISTS idx_user_fav_brands_user ON user_favorite_brands(user_id);
