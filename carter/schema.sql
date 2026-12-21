-- Anime Card Collection & Arena Battles (Gacha Card RPG)
-- PostgreSQL Schema (idempotent initialization)

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Global dynamic bot settings & feature switches
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       JSONB NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Users table
CREATE TABLE IF NOT EXISTS users (
    id                  BIGINT PRIMARY KEY,               -- Telegram user_id
    username            TEXT,
    first_name          TEXT NOT NULL DEFAULT '',
    language            TEXT NOT NULL DEFAULT 'uz' CHECK (language IN ('uz', 'ru')),
    coins               BIGINT NOT NULL DEFAULT 500 CHECK (coins >= 0),
    gems                BIGINT NOT NULL DEFAULT 15 CHECK (gems >= 0),
    elo                 INTEGER NOT NULL DEFAULT 1000 CHECK (elo >= 0),
    wins_pve            INTEGER NOT NULL DEFAULT 0,
    losses_pve          INTEGER NOT NULL DEFAULT 0,
    wins_pvp            INTEGER NOT NULL DEFAULT 0,
    losses_pvp          INTEGER NOT NULL DEFAULT 0,
    chests_opened       INTEGER NOT NULL DEFAULT 0,
    pity_counter        INTEGER NOT NULL DEFAULT 0,
    free_spins_bonus    INTEGER NOT NULL DEFAULT 1 CHECK (free_spins_bonus >= 0),
    last_free_spin_at   TIMESTAMPTZ,
    vip_until           TIMESTAMPTZ,
    streak_count        INTEGER NOT NULL DEFAULT 0,
    last_streak_claim   DATE,
    referred_by         BIGINT REFERENCES users(id) ON DELETE SET NULL,
    referrals_count     INTEGER NOT NULL DEFAULT 0,
    is_banned           BOOLEAN NOT NULL DEFAULT FALSE,
    ban_reason          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_active_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_users_username ON users (LOWER(username));
CREATE INDEX IF NOT EXISTS idx_users_elo ON users (elo DESC);
CREATE INDEX IF NOT EXISTS idx_users_last_active ON users (last_active_at DESC);

-- Master card templates catalog (seeded from Jikan API v4, Kaggle dataset, or Admin)
CREATE TABLE IF NOT EXISTS cards (
    id              BIGSERIAL PRIMARY KEY,
    mal_id          BIGINT UNIQUE,                    -- Jikan / MyAnimeList character ID (nullable for manual/kaggle)
    external_key    TEXT UNIQUE,                      -- Deduplication key for Kaggle / manual imports
    name            TEXT NOT NULL,
    anime_title     TEXT NOT NULL,
    description_uz  TEXT NOT NULL DEFAULT '',
    description_ru  TEXT NOT NULL DEFAULT '',
    rarity          TEXT NOT NULL CHECK (rarity IN ('common', 'rare', 'epic', 'legendary', 'mythic')),
    element         TEXT NOT NULL CHECK (element IN ('fire', 'water', 'wind', 'earth', 'light', 'dark')),
    char_class      TEXT NOT NULL CHECK (char_class IN ('warrior', 'mage', 'assassin', 'tank', 'archer', 'support')),
    base_hp         INTEGER NOT NULL CHECK (base_hp > 0),
    base_atk        INTEGER NOT NULL CHECK (base_atk > 0),
    base_def        INTEGER NOT NULL CHECK (base_def > 0),
    base_spd        INTEGER NOT NULL CHECK (base_spd > 0),
    base_power      INTEGER NOT NULL CHECK (base_power > 0),
    image_url       TEXT,
    image_local     TEXT,                             -- Cached local file path under assets/cards_cache/
    favorites       INTEGER NOT NULL DEFAULT 0,
    source          TEXT NOT NULL DEFAULT 'manual',   -- 'jikan', 'kaggle', 'manual'
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cards_rarity ON cards (rarity) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_cards_anime ON cards (LOWER(anime_title)) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_cards_power ON cards (base_power DESC) WHERE is_active = TRUE;

-- User owned cards (unique per user + card template + star level; duplicates increment quantity)
CREATE TABLE IF NOT EXISTS user_cards (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    card_id     BIGINT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    stars       SMALLINT NOT NULL DEFAULT 1 CHECK (stars BETWEEN 1 AND 5),
    quantity    INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 0),
    hp          INTEGER NOT NULL,
    atk         INTEGER NOT NULL,
    def         INTEGER NOT NULL,
    spd         INTEGER NOT NULL,
    power       INTEGER NOT NULL,
    acquired_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, card_id, stars)
);

CREATE INDEX IF NOT EXISTS idx_user_cards_user ON user_cards (user_id);
CREATE INDEX IF NOT EXISTS idx_user_cards_power ON user_cards (user_id, power DESC);
CREATE INDEX IF NOT EXISTS idx_user_cards_stars ON user_cards (user_id, stars);

-- 3-card battle deck per user
CREATE TABLE IF NOT EXISTS user_decks (
    user_id      BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slot         SMALLINT NOT NULL CHECK (slot BETWEEN 1 AND 3),
    user_card_id BIGINT NOT NULL REFERENCES user_cards(id) ON DELETE CASCADE,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, slot),
    UNIQUE (user_id, user_card_id)
);

-- Chest opening audit log
CREATE TABLE IF NOT EXISTS chest_logs (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    chest_type  TEXT NOT NULL CHECK (chest_type IN ('free', 'standard', 'premium', 'admin')),
    card_id     BIGINT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    rarity      TEXT NOT NULL,
    was_pity    BOOLEAN NOT NULL DEFAULT FALSE,
    cost_coins  INTEGER NOT NULL DEFAULT 0,
    cost_gems   INTEGER NOT NULL DEFAULT 0,
    cost_stars  INTEGER NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chest_logs_user ON chest_logs (user_id, created_at DESC);

-- Arena battles log
CREATE TABLE IF NOT EXISTS battles (
    id              BIGSERIAL PRIMARY KEY,
    mode            TEXT NOT NULL CHECK (mode IN ('pve', 'pvp_live', 'pvp_ranked')),
    player1_id      BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    player2_id      BIGINT REFERENCES users(id) ON DELETE SET NULL,
    winner_id       BIGINT REFERENCES users(id) ON DELETE SET NULL, -- NULL for bot win in PvE or draw
    p1_elo_delta    INTEGER NOT NULL DEFAULT 0,
    p2_elo_delta    INTEGER NOT NULL DEFAULT 0,
    coins_reward    INTEGER NOT NULL DEFAULT 0,
    gems_reward     INTEGER NOT NULL DEFAULT 0,
    turns_count     INTEGER NOT NULL DEFAULT 0,
    battle_log      JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_battles_p1 ON battles (player1_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_battles_p2 ON battles (player2_id, created_at DESC);

-- PvP matchmaking queue (for live PvP matching)
CREATE TABLE IF NOT EXISTS pvp_queue (
    user_id     BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    elo         INTEGER NOT NULL,
    deck_power  INTEGER NOT NULL,
    joined_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Player Marketplace listings
CREATE TABLE IF NOT EXISTS marketplace_listings (
    id              BIGSERIAL PRIMARY KEY,
    seller_id       BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    card_id         BIGINT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    stars           SMALLINT NOT NULL CHECK (stars BETWEEN 1 AND 5),
    currency        TEXT NOT NULL CHECK (currency IN ('coins', 'gems')),
    price           BIGINT NOT NULL CHECK (price > 0),
    commission_pct  NUMERIC(5,2) NOT NULL DEFAULT 5.00,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'sold', 'cancelled')),
    buyer_id        BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sold_at         TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_market_active ON marketplace_listings (status, created_at DESC) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS idx_market_seller ON marketplace_listings (seller_id, status);

-- Telegram Stars (XTR) payments ledger
CREATE TABLE IF NOT EXISTS payments (
    id                          BIGSERIAL PRIMARY KEY,
    user_id                     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    product_id                  TEXT NOT NULL,
    currency                    TEXT NOT NULL DEFAULT 'XTR',
    amount_stars                INTEGER NOT NULL CHECK (amount_stars > 0),
    telegram_payment_charge_id  TEXT UNIQUE NOT NULL,
    provider_payment_charge_id  TEXT,
    payload                     TEXT NOT NULL,
    status                      TEXT NOT NULL DEFAULT 'completed',
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_payments_user ON payments (user_id, created_at DESC);

-- Daily quests progress per user per UTC day
CREATE TABLE IF NOT EXISTS user_daily_quests (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    quest_date   DATE NOT NULL,
    quest_code   TEXT NOT NULL,
    target       INTEGER NOT NULL,
    progress     INTEGER NOT NULL DEFAULT 0,
    reward_coins INTEGER NOT NULL DEFAULT 0,
    reward_gems  INTEGER NOT NULL DEFAULT 0,
    claimed      BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (user_id, quest_date, quest_code)
);

CREATE INDEX IF NOT EXISTS idx_quests_user_date ON user_daily_quests (user_id, quest_date);

-- Referrals history
CREATE TABLE IF NOT EXISTS referrals (
    id          BIGSERIAL PRIMARY KEY,
    referrer_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    referee_id  BIGINT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    bonus_coins INTEGER NOT NULL DEFAULT 0,
    bonus_spins INTEGER NOT NULL DEFAULT 0,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Default global settings (inserted only if missing)
INSERT INTO settings (key, value, description) VALUES
    ('maintenance_mode', 'false'::jsonb, 'Global maintenance mode ON/OFF'),
    ('arena_enabled', 'true'::jsonb, 'Arena battles ON/OFF'),
    ('gacha_enabled', 'true'::jsonb, 'Chests & Gacha ON/OFF'),
    ('marketplace_enabled', 'true'::jsonb, 'Player Marketplace ON/OFF'),
    ('stars_enabled', 'true'::jsonb, 'Telegram Stars payments ON/OFF'),
    ('drop_rates', '{"common": 55.0, "rare": 25.0, "epic": 13.0, "legendary": 5.5, "mythic": 1.5}'::jsonb, 'Card rarity drop rates (%)'),
    ('marketplace_commission_pct', '5.0'::jsonb, 'Marketplace commission percentage'),
    ('free_spin_hours', '6'::jsonb, 'Cooldown hours between free spins'),
    ('pity_threshold', '30'::jsonb, 'Guaranteed Legendary+ every N openings'),
    ('standard_chest_coins', '250'::jsonb, 'Standard chest price in coins'),
    ('premium_chest_gems', '40'::jsonb, 'Premium chest price in gems')
ON CONFLICT (key) DO NOTHING;
