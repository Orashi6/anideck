-- Migration 003: Give new users 3 starter free spins by default
ALTER TABLE users ALTER COLUMN free_spins_bonus SET DEFAULT 3;
