-- Migration 004: Rebalance existing catalog card rarities across all 5 tiers
-- Needed when initial imports fetched only top-favorited characters from Jikan/AniList,
-- leaving 0 common/rare/epic cards and causing Gacha fallback to always return legendary/mythic.

WITH ranked AS (
    SELECT
        id,
        char_class,
        rarity AS old_rarity,
        ROW_NUMBER() OVER (ORDER BY favorites DESC, id ASC) AS rn,
        COUNT(*) OVER () AS total
    FROM cards
    WHERE is_active = TRUE
),
assigned AS (
    SELECT
        id,
        char_class,
        old_rarity,
        CASE
            WHEN total < 5 THEN old_rarity
            WHEN rn <= GREATEST(1, FLOOR(total * 0.04)) THEN 'mythic'
            WHEN rn <= GREATEST(2, FLOOR(total * 0.14)) THEN 'legendary'
            WHEN rn <= GREATEST(3, FLOOR(total * 0.32)) THEN 'epic'
            WHEN rn <= GREATEST(4, FLOOR(total * 0.60)) THEN 'rare'
            ELSE 'common'
        END AS new_rarity
    FROM ranked
),
scales AS (
    SELECT
        a.id,
        a.old_rarity,
        a.new_rarity,
        CASE a.old_rarity
            WHEN 'mythic' THEN 1.0
            WHEN 'legendary' THEN 0.82
            WHEN 'epic' THEN 0.66
            WHEN 'rare' THEN 0.54
            ELSE 0.44
        END AS old_mult,
        CASE a.new_rarity
            WHEN 'mythic' THEN 1.0
            WHEN 'legendary' THEN 0.82
            WHEN 'epic' THEN 0.66
            WHEN 'rare' THEN 0.54
            ELSE 0.44
        END AS new_mult
    FROM assigned a
)
UPDATE cards c
SET
    rarity     = s.new_rarity,
    base_hp    = GREATEST(300, ROUND(c.base_hp  * (s.new_mult / s.old_mult))::int),
    base_atk   = GREATEST(70,  ROUND(c.base_atk * (s.new_mult / s.old_mult))::int),
    base_def   = GREATEST(50,  ROUND(c.base_def * (s.new_mult / s.old_mult))::int),
    base_spd   = GREATEST(50,  ROUND(c.base_spd * (s.new_mult / s.old_mult))::int),
    base_power = GREATEST(
        100,
        ROUND(
            GREATEST(300, ROUND(c.base_hp  * (s.new_mult / s.old_mult))) * 0.45 +
            GREATEST(70,  ROUND(c.base_atk * (s.new_mult / s.old_mult))) * 2.20 +
            GREATEST(50,  ROUND(c.base_def * (s.new_mult / s.old_mult))) * 1.60 +
            GREATEST(50,  ROUND(c.base_spd * (s.new_mult / s.old_mult))) * 1.30
        )::int
    )
FROM scales s
WHERE c.id = s.id AND c.rarity <> s.new_rarity;
