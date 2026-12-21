# Anime Kartochkalar Kolleksiyasi va Arena Janglari (Gacha Card RPG Bot)

Python 3.11+, `aiogram 3.x`, `PostgreSQL + asyncpg`, `aiohttp` (Jikan API v4), `kagglehub` (`syahrulapriansyah2/anime-characters`) va `Pillow` asosida yaratilgan toʻliq koʻp tilli (`uz` / `ru`) Telegram Gacha Card RPG bot.

## Asosiy imkoniyatlar

### 1-bosqich
- **Koʻp tillilik (i18n):** Oʻzbek (`uz`) va Rus (`ru`) tillari (`locales/uz.json`, `locales/ru.json` — 428 ta bir xil kalit).
- **Kartochkalar va yulduz tizimi:** Common / Rare / Epic / Legendary / Mythic, dublikatlar, `3 dublikat + Tanga` evaziga `1⭐ → 5⭐` kuchaytirish (+20% statlar), Pillow karta dizayni.
- **Sandiqlar (Gacha):** Bepul Spin (6 soat, VIP da 3 soat), Standart sandiq, Premium sandiq (Epic+ kafolat), Pity (har 30 ochilishda Legendary+).
- **Arena va Koloda:** 3 talik koloda, turn-based jang (`SPD` navbat, `ATK/DEF`, Critical, Dodge, Element ustunligi, Hujum / Kuchli zarba / Himoya / Almashtirish), PvE, Jonli PvP va Reyting PvP (ELO), Pillow jang ekrani.
- **Iqtisodiyot:** Tanga, Olmos, Telegram Stars (`XTR`) doʻkoni (Olmos paketlari, Premium sandiq, VIP, Battle Pass Premium), Oʻyinchilar bozori (komissiya bilan).
- **Qoʻshimcha:** Kunlik vazifalar, 7 kunlik Streak, Reyting (ELO / Koloda / Kolleksiya), Referal tizimi, Jikan API v4 va Kaggle import skriptlari.

### 2-bosqich
- **Cheksiz Minora (`/tower`):** PvE Dungeon, har 10-qavatda Boss (kafolatlangan Epic/Legendary karta), haftalik TOP-10 Gems payout.
- **Ekspeditsiyalar (`/expeditions`):** Kolodada boʻlmagan kartalarni 2 / 6 / 12 soatga yuborib Tanga, Olmos va Shards ishlash (VIP va Gems bilan qoʻshimcha slot).
- **Battle Pass (`/pass`):** 30 kunlik / 30 darajali Free va Premium (Stars) yoʻlaklari, mavsumiy Mythic karta va profil ramkasi.
- **P2P Trade (`/trade`):** Ikkala oʻyinchi tasdiqlashi bilan xavfsiz almashtirish; taklif oʻzgarsa tasdiqlar avtomatik bekor boʻladi.
- **Auksion Uyi (`/auction`):** Mythic va 4–5⭐ kartalar uchun 24 soatlik ochiq savdo, eski yetakchiga avtomatik qaytarish va muddat tugaganda yopish.
- **Deep Arena:** Anime sinergiyasi (`+15% ATK, +10% HP`), Element sinergiyasi (`+10% HP, +10% DEF`), Legendary/Mythic passivlar (`start_shield`, `regen_5`, `def_shred_15`), Pillow natija/replay PNG (zarar, MVP karta).
- **Profil, Yutuqlar va Unvonlar (`/profile`, `/achievements`):** Ramkali shaxsiy PNG profil kartasi, yutuqlar, unvonlar va ochiladigan ramkalar.
- **Limited Banner va Promo-kodlar (`/promo`):** Admin paneldan maʼlum anime uchun rate-up banner va cheklangan promo-kodlar yaratish.
- **Xavfsizlik:** `AntiAbuseMiddleware` (callback spam rate-limit + per-user `asyncio.Lock`) va PostgreSQL `FOR UPDATE` tranzaksiyalari.

### Admin Panel (`/admin`)
- Statistika (1- va 2-bosqich).
- Global ON/OFF tugmalar: `maintenance_mode`, `arena_enabled`, `gacha_enabled`, `marketplace_enabled`, `stars_enabled`, `tower_enabled`, `expeditions_enabled`, `battle_pass_enabled`, `trade_enabled`, `auction_enabled`, `achievements_enabled`, `banners_enabled`, `promo_enabled`.
- Drop rate va bozor komissiyasi, banner va promo-kod yaratish, auksionlarni yopish, haftalik Minora TOP-10 payout, foydalanuvchi boshqaruvi, broadcast, qoʻlda karta qoʻshish va Jikan API import.

## Buyruqlar

| Buyruq | Tavsif |
|---|---|
| `/start` | Botni boshlash va til tanlash |
| `/chests` | Sandiqlar va Limited Banner |
| `/collection` | Kolleksiya (filtr, saralash, upgrade) |
| `/deck` | 3 kartalik jangovar koloda |
| `/arena` | PvE / Jonli PvP / Reyting PvP |
| `/tower` | Cheksiz Minora (PvE Dungeon) |
| `/expeditions` | AFK ekspeditsiyalar |
| `/pass` | Mavsumiy Battle Pass |
| `/trade` | P2P karta/valyuta almashtirish |
| `/auction` | 24 soatlik auksion |
| `/achievements` | Yutuqlar, unvonlar va ramkalar |
| `/promo <KOD>` | Promo-kodni faollashtirish |
| `/market` | Oʻyinchilar bozori |
| `/shop` | Telegram Stars (`XTR`) doʻkoni |
| `/quests` | Kunlik vazifalar va Streak |
| `/leaderboard` | Reyting (ELO / Koloda / Kolleksiya) |
| `/profile` | Shaxsiy PNG profil kartasi |
| `/settings` | Til sozlamalari |
| `/admin` | Admin panel (faqat `ADMIN_IDS`) |

## Ishga tushirish

1. **Kutubxonalarni oʻrnatish:**
   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **`.env` faylini sozlash:**
   ```bash
   cp .env.example .env
   ```
   `BOT_TOKEN`, `DATABASE_URL` va `ADMIN_IDS` qiymatlarini kiriting.

3. **PostgreSQL sxema va migratsiyalar:**
   Bot ishga tushganda `schema.sql` va `database/migrations/*.sql` avtomatik bajariladi (`schema_migrations` jadvali orqali).
   Qoʻlda bajarish uchun:
   ```bash
   psql "$DATABASE_URL" -f schema.sql
   psql "$DATABASE_URL" -f database/migrations/002_phase2_extensions.sql
   ```

4. **Kartalar katalogini toʻldirish:**
   - **Jikan API v4:**
     ```bash
     python scripts/sync_jikan.py --limit 60 --start-page 1
     ```
   - **Kaggle (`syahrulapriansyah2/anime-characters`):**
     ```bash
     python scripts/import_kaggle.py --limit 200
     # yoki oldindan yuklangan papka boʻyicha:
     python scripts/import_kaggle.py --path /path/to/dataset --limit 200
     ```

5. **Botni ishga tushirish:**
   ```bash
   python main.py
   ```
# anideck
