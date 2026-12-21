from handlers import (
    achievements,
    admin,
    arena,
    auction,
    battle_pass,
    collection,
    expeditions,
    gacha,
    leaderboard,
    marketplace,
    promo,
    quests,
    shop,
    start,
    tower,
    trade,
)

ALL_ROUTERS = [
    admin.router,
    start.router,
    promo.router,
    gacha.router,
    collection.router,
    arena.router,
    tower.router,
    expeditions.router,
    battle_pass.router,
    trade.router,
    auction.router,
    achievements.router,
    shop.router,
    marketplace.router,
    quests.router,
    leaderboard.router,
]

__all__ = ["ALL_ROUTERS"]
