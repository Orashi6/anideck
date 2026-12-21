from __future__ import annotations

from typing import Any, Dict, List

DAILY_QUEST_DEFS: List[Dict[str, Any]] = [
    {
        "code": "open_chests",
        "title_key": "quests.q_open_chests",
        "target": 2,
        "reward_coins": 160,
        "reward_gems": 3,
    },
    {
        "code": "win_pve",
        "title_key": "quests.q_win_pve",
        "target": 2,
        "reward_coins": 200,
        "reward_gems": 2,
    },
    {
        "code": "play_pvp",
        "title_key": "quests.q_play_pvp",
        "target": 1,
        "reward_coins": 180,
        "reward_gems": 4,
    },
    {
        "code": "upgrade_card",
        "title_key": "quests.q_upgrade_card",
        "target": 1,
        "reward_coins": 150,
        "reward_gems": 2,
    },
]
