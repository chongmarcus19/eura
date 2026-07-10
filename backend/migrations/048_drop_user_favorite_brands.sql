-- Convergence cleanup PR D-1 (board #314/#319 item 3): drop the favorite-brands table.
--
-- The brand-picker is a closet-first manual-curation surface the product rejects
-- (mart_factory deliberately never read user_favorite_brands; Eura learns brand
-- affinity implicitly via the toward/away ledger). Its only consumers were the
-- 5 closet_db brand methods (search_brands / get_favorite_brands /
-- get_favorite_brand_names / add_favorite_brand / remove_favorite_brand) and the
-- 4 /mart/brands* routes — all deleted in this PR alongside the frontend picker.
-- After that removal the table has ZERO readers/writers.

DROP TABLE IF EXISTS user_favorite_brands;
