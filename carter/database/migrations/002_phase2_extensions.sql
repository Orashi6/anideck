-- Phase 2 Extensions Migration (non-destructive, idempotent)
-- Adds: Endless Tower, Expeditions, Battle Pass, P2P Trade, Auction House,
--       Achievements & Titles, Profile Frames, Shards, Limited Banners, Promo Codes.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version    TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Extend users table safely for Phase 2 features
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS shards              BIGINT NOT NULL DEFAULT 0 CHECK (shards >= 0),
    ADD COLUMN IF NOT EXISTS extra_exp_slots     SMALLINT NOT NULL DEFAULT 0 CHECK (extra_exp_slots >= 0),
    ADD COLUMN IF NOT EXISTS active_title        TEXT,
    ADD COLUMN IF NOT EXISTS active_frame        TEXT NOT NULL DEFAULT 'default',
    ADD COLUMN IF NOT EXISTS unlocked_frames     JSONB NOT NULL DEFAULT '["default"]'::jsonb,
    ADD COLUMN IF NOT EXISTS market_sales_count  INTEGER NOT NULL DEFAULT 0 CHECK (market_sales_count >= 0),
    ADD COLUMN IF NOT EXISTS expeditions_done    INTEGER NOT NULL DEFAULT 0 CHECK (expeditions_done >= 0);

-- Extend battles mode CHECK constraint safely to include 'tower'
ALTER TABLE battles DROP CONSTRAINT IF EXISTS battles_mode_check;
ALTER TABLE battles ADD CONSTRAINT battles_mode_check
    CHECK (mode IN ('pve', 'pvp_live', 'pvp_ranked', 'tower'));

-- Extend chest_logs chest_type CHECK to include 'banner' and 'tower'
ALTER TABLE chest_logs DROP CONSTRAINT IF EXISTS chest_logs_chest_type_check;
ALTER TABLE chest_logs ADD CONSTRAINT chest_logs_chest_type_check
    CHECK (chest_type IN ('free', 'standard', 'premium', 'banner', 'tower', 'admin'));

-- 1. Endless Tower (Cheksiz Minora)
CREATE TABLE IF NOT EXISTS tower_progress (
    user_id            BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    highest_floor      INTEGER NOT NULL DEFAULT 0 CHECK (highest_floor >= 0),
    current_floor      INTEGER NOT NULL DEFAULT 1 CHECK (current_floor >= 1),
    weekly_floor       INTEGER NOT NULL DEFAULT 0 CHECK (weekly_floor >= 0),
    week_key           TEXT NOT NULL DEFAULT '',
    total_clears       INTEGER NOT NULL DEFAULT 0 CHECK (total_clears >= 0),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tower_weekly ON tower_progress (week_key, weekly_floor DESC, updated_at ASC);
CREATE INDEX IF NOT EXISTS idx_tower_highest ON tower_progress (highest_floor DESC);

CREATE TABLE IF NOT EXISTS tower_floor_claims (
    user_id    BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    floor      INTEGER NOT NULL CHECK (floor >= 1),
    claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, floor)
);

-- 2. Expeditions (AFK / Passiv Daromad)
CREATE TABLE IF NOT EXISTS expeditions (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_card_id    BIGINT NOT NULL REFERENCES user_cards(id) ON DELETE CASCADE,
    card_id         BIGINT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    rarity          TEXT NOT NULL,
    stars           SMALLINT NOT NULL,
    duration_hours  SMALLINT NOT NULL CHECK (duration_hours IN (2, 6, 12)),
    reward_coins    INTEGER NOT NULL DEFAULT 0,
    reward_gems     INTEGER NOT NULL DEFAULT 0,
    reward_shards   INTEGER NOT NULL DEFAULT 0,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ends_at         TIMESTAMPTZ NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'claimed', 'cancelled')),
    claimed_at      TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_expeditions_user_status ON expeditions (user_id, status);
CREATE INDEX IF NOT EXISTS idx_expeditions_ends ON expeditions (ends_at) WHERE status = 'active';

-- 3. Battle Pass (30-day seasonal, 30 levels)
CREATE TABLE IF NOT EXISTS battle_pass_seasons (
    season_id     INTEGER PRIMARY KEY,
    title         TEXT NOT NULL,
    starts_at     TIMESTAMPTZ NOT NULL,
    ends_at       TIMESTAMPTZ NOT NULL,
    mythic_card_id BIGINT REFERENCES cards(id) ON DELETE SET NULL,
    frame_code    TEXT NOT NULL DEFAULT 'season_s1',
    is_active     BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS battle_pass_progress (
    user_id              BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    season_id            INTEGER NOT NULL REFERENCES battle_pass_seasons(season_id) ON DELETE CASCADE,
    xp                   INTEGER NOT NULL DEFAULT 0 CHECK (xp >= 0),
    level                SMALLINT NOT NULL DEFAULT 1 CHECK (level BETWEEN 1 AND 30),
    is_premium           BOOLEAN NOT NULL DEFAULT FALSE,
    claimed_free_levels  JSONB NOT NULL DEFAULT '[]'::jsonb,
    claimed_prem_levels  JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, season_id)
);

-- 4. P2P Direct Trade
CREATE TABLE IF NOT EXISTS trades (
    id                 BIGSERIAL PRIMARY KEY,
    initiator_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    partner_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    init_user_card_id  BIGINT REFERENCES user_cards(id) ON DELETE SET NULL,
    init_card_id       BIGINT REFERENCES cards(id) ON DELETE SET NULL,
    init_stars         SMALLINT,
    init_coins         BIGINT NOT NULL DEFAULT 0 CHECK (init_coins >= 0),
    init_gems          BIGINT NOT NULL DEFAULT 0 CHECK (init_gems >= 0),
    part_user_card_id  BIGINT REFERENCES user_cards(id) ON DELETE SET NULL,
    part_card_id       BIGINT REFERENCES cards(id) ON DELETE SET NULL,
    part_stars         SMALLINT,
    part_coins         BIGINT NOT NULL DEFAULT 0 CHECK (part_coins >= 0),
    part_gems          BIGINT NOT NULL DEFAULT 0 CHECK (part_gems >= 0),
    init_confirmed     BOOLEAN NOT NULL DEFAULT FALSE,
    part_confirmed     BOOLEAN NOT NULL DEFAULT FALSE,
    status             TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'cancelled', 'expired')),
    revision           INTEGER NOT NULL DEFAULT 1,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_trades_users ON trades (initiator_id, partner_id, status);

-- 5. Auction House (24-hour bidding for Mythic & 4-5 star cards)
CREATE TABLE IF NOT EXISTS auctions (
    id              BIGSERIAL PRIMARY KEY,
    seller_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    card_id         BIGINT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    stars           SMALLINT NOT NULL CHECK (stars BETWEEN 1 AND 5),
    currency        TEXT NOT NULL CHECK (currency IN ('coins', 'gems')),
    start_price     BIGINT NOT NULL CHECK (start_price > 0),
    min_increment   BIGINT NOT NULL DEFAULT 50 CHECK (min_increment > 0),
    current_bid     BIGINT NOT NULL DEFAULT 0 CHECK (current_bid >= 0),
    leader_id       BIGINT REFERENCES users(id) ON DELETE SET NULL,
    commission_pct  NUMERIC(5,2) NOT NULL DEFAULT 5.00,
    ends_at         TIMESTAMPTZ NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'settled', 'cancelled')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    settled_at      TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_auctions_active ON auctions (status, ends_at) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS auction_bids (
    id          BIGSERIAL PRIMARY KEY,
    auction_id  BIGINT NOT NULL REFERENCES auctions(id) ON DELETE CASCADE,
    bidder_id   BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    amount      BIGINT NOT NULL CHECK (amount > 0),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_auction_bids_auction ON auction_bids (auction_id, amount DESC);

-- 6. Achievements & Titles
CREATE TABLE IF NOT EXISTS user_achievements (
    user_id          BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    achievement_code TEXT NOT NULL,
    unlocked_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    claimed          BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (user_id, achievement_code)
);

-- 7. Seasonal Limited Banners
CREATE TABLE IF NOT EXISTS limited_banners (
    id              BIGSERIAL PRIMARY KEY,
    title           TEXT NOT NULL,
    anime_title     TEXT NOT NULL,
    rate_multiplier NUMERIC(4,2) NOT NULL DEFAULT 2.00 CHECK (rate_multiplier >= 1.00),
    cost_gems       INTEGER NOT NULL DEFAULT 30 CHECK (cost_gems >= 0),
    cost_coins      INTEGER NOT NULL DEFAULT 400 CHECK (cost_coins >= 0),
    starts_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ends_at         TIMESTAMPTZ NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_by      BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_banners_active ON limited_banners (is_active, ends_at);

-- 8. Promo Codes
CREATE TABLE IF NOT EXISTS promo_codes (
    code          TEXT PRIMARY KEY,
    reward_coins  INTEGER NOT NULL DEFAULT 0 CHECK (reward_coins >= 0),
    reward_gems   INTEGER NOT NULL DEFAULT 0 CHECK (reward_gems >= 0),
    reward_spins  INTEGER NOT NULL DEFAULT 0 CHECK (reward_spins >= 0),
    reward_card_id BIGINT REFERENCES cards(id) ON DELETE SET NULL,
    max_uses      INTEGER NOT NULL DEFAULT 100 CHECK (max_uses >= 1),
    used_count    INTEGER NOT NULL DEFAULT 0 CHECK (used_count >= 0),
    expires_at    TIMESTAMPTZ,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_by    BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS promo_redemptions (
    code        TEXT NOT NULL REFERENCES promo_codes(code) ON DELETE CASCADE,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    redeemed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (code, user_id)
);

-- Seed Phase 2 feature switches & settings
INSERT INTO settings (key, value, description) VALUES
    ('tower_enabled', 'true'::jsonb, 'Endless Tower PvE Dungeon ON/OFF'),
    ('expeditions_enabled', 'true'::jsonb, 'AFK Expeditions ON/OFF'),
    ('battle_pass_enabled', 'true'::jsonb, 'Seasonal Battle Pass ON/OFF'),
    ('trade_enabled', 'true'::jsonb, 'Direct P2P Trade ON/OFF'),
    ('auction_enabled', 'true'::jsonb, 'Auction House ON/OFF'),
    ('achievements_enabled', 'true'::jsonb, 'Achievements & Titles ON/OFF'),
    ('banners_enabled', 'true'::jsonb, 'Limited Event Banners ON/OFF'),
    ('promo_enabled', 'true'::jsonb, 'Promo Codes ON/OFF'),
    ('extra_exp_slot_gems', '80'::jsonb, 'Cost in Gems to unlock +1 expedition slot'),
    ('tower_last_payout_week', '""'::jsonb, 'Last ISO week key paid out for Tower TOP-10')
ON CONFLICT (key) DO NOTHING;

-- Seed Season 1 Battle Pass if missing
INSERT INTO battle_pass_seasons (season_id, title, starts_at, ends_at, frame_code, is_active)
VALUES (1, 'Season 1: Rising Legends', NOW(), NOW() + INTERVAL '30 days', 'season_s1', TRUE)
ON CONFLICT (season_id) DO NOTHING;
