from __future__ import annotations

import random
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Element advantage wheel: attacker -> defender it counters (+25% damage)
ELEMENT_BEATS: Dict[str, str] = {
    "fire": "wind",
    "wind": "earth",
    "earth": "water",
    "water": "fire",
}

RARITY_CRIT_BONUS: Dict[str, float] = {
    "common": 0.08,
    "rare": 0.11,
    "epic": 0.14,
    "legendary": 0.18,
    "mythic": 0.22,
}

CLASS_MODS: Dict[str, Dict[str, float]] = {
    "warrior": {"dmg": 1.05, "dodge": 0.00},
    "mage": {"dmg": 1.12, "dodge": -0.02},
    "assassin": {"dmg": 1.08, "dodge": 0.09},
    "tank": {"dmg": 0.92, "dodge": 0.00},
    "archer": {"dmg": 1.06, "dodge": 0.05},
    "support": {"dmg": 0.95, "dodge": 0.04},
}


def element_multiplier(attacker_el: str, defender_el: str) -> Tuple[float, str]:
    a = attacker_el.lower()
    d = defender_el.lower()
    if (a == "light" and d == "dark") or (a == "dark" and d == "light"):
        return 1.25, "adv"
    if ELEMENT_BEATS.get(a) == d:
        return 1.25, "adv"
    if ELEMENT_BEATS.get(d) == a:
        return 0.80, "weak"
    return 1.0, "neutral"


def infer_passive(rarity: str, char_class: str) -> Optional[str]:
    """Assigns passive skills to Legendary and Mythic cards."""
    if rarity not in ("legendary", "mythic"):
        return None
    if char_class in ("tank", "warrior"):
        return "start_shield"     # Battle start shield absorbing 25% max HP
    if char_class in ("support", "mage"):
        return "regen_5"          # Restores 5% HP each turn
    return "def_shred_15"         # Ignores 15% of enemy DEF on every attack


def detect_deck_synergy(fighters: List["BattleFighter"]) -> List[Dict[str, str]]:
    """Checks 3-card deck synergy: same anime (+15% ATK, +10% HP) or same element (+10% HP, +10% DEF)."""
    if len(fighters) < 3:
        return []
    synergies: List[Dict[str, str]] = []
    animes = {f.anime_title.strip().lower() for f in fighters if f.anime_title.strip()}
    if len(animes) == 1:
        synergies.append({"type": "anime", "value": fighters[0].anime_title})
        for f in fighters:
            f.atk = int(round(f.atk * 1.15))
            f.max_hp = int(round(f.max_hp * 1.10))
            f.hp = f.max_hp
    elements = {f.element.strip().lower() for f in fighters if f.element.strip()}
    if len(elements) == 1:
        synergies.append({"type": "element", "value": fighters[0].element})
        for f in fighters:
            f.max_hp = int(round(f.max_hp * 1.10))
            f.hp = f.max_hp
            f.def_stat = int(round(f.def_stat * 1.10))
    return synergies


def calc_damage(
    attacker: "BattleFighter",
    defender: "BattleFighter",
    *,
    heavy: bool = False,
) -> Dict[str, Any]:
    spd_ratio = (defender.spd - attacker.spd) / max(100.0, float(attacker.spd + defender.spd))
    class_dodge = CLASS_MODS.get(defender.char_class, {}).get("dodge", 0.0)
    dodge_chance = max(0.03, min(0.20, 0.05 + spd_ratio * 0.20 + class_dodge * 0.75))
    if random.random() < dodge_chance:
        return {"dodged": True, "damage": 0, "crit": False, "el_flag": "neutral", "blocked": defender.defending, "shredded": False}

    shredded = attacker.passive == "def_shred_15"
    eff_def = defender.def_stat * (0.85 if shredded else 1.0)

    # Punchy RPG pacing (~10-18 turns per 3v3 match instead of 60+)
    power_mult = 1.85 if heavy else 1.0
    class_dmg = CLASS_MODS.get(attacker.char_class, {}).get("dmg", 1.0)
    raw = attacker.atk * 2.15 * power_mult * class_dmg
    mitigation = 100.0 / (100.0 + eff_def * 0.42)
    dmg = raw * mitigation

    el_mult, el_flag = element_multiplier(attacker.element, defender.element)
    dmg *= el_mult

    crit_chance = RARITY_CRIT_BONUS.get(attacker.rarity, 0.12) + (0.08 if heavy else 0.0)
    is_crit = random.random() < crit_chance
    if is_crit:
        dmg *= 1.60

    blocked = defender.defending
    if blocked:
        dmg *= 0.55

    dmg *= random.uniform(0.93, 1.07)
    final_dmg = max(25, int(round(dmg)))
    return {"dodged": False, "damage": final_dmg, "crit": is_crit, "el_flag": el_flag, "blocked": blocked, "shredded": shredded}


@dataclass
class BattleFighter:
    name: str
    anime_title: str
    rarity: str
    element: str
    char_class: str
    stars: int
    max_hp: int
    hp: int
    atk: int
    def_stat: int
    spd: int
    image_url: Optional[str] = None
    image_local: Optional[str] = None
    defending: bool = False
    resting: bool = False
    passive: Optional[str] = None
    shield: int = 0
    damage_dealt: int = 0

    @property
    def alive(self) -> bool:
        return self.hp > 0

    def to_render_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "anime_title": self.anime_title,
            "rarity": self.rarity,
            "element": self.element,
            "char_class": self.char_class,
            "stars": self.stars,
            "max_hp": self.max_hp,
            "hp": max(0, self.hp),
            "atk": self.atk,
            "def": self.def_stat,
            "spd": self.spd,
            "image_url": self.image_url,
            "image_local": self.image_local,
            "defending": self.defending or self.shield > 0,
        }

    @classmethod
    def from_card_dict(cls, c: Dict[str, Any]) -> "BattleFighter":
        hp = int(c.get("hp", c.get("base_hp", 500)))
        rarity = str(c.get("rarity", "common"))
        char_class = str(c.get("char_class", "warrior"))
        passive = infer_passive(rarity, char_class)
        return cls(
            name=str(c.get("name", "Hero")),
            anime_title=str(c.get("anime_title", "Anime")),
            rarity=rarity,
            element=str(c.get("element", "fire")),
            char_class=char_class,
            stars=int(c.get("stars", 1)),
            max_hp=hp,
            hp=hp,
            atk=int(c.get("atk", c.get("base_atk", 100))),
            def_stat=int(c.get("def", c.get("base_def", 80))),
            spd=int(c.get("spd", c.get("base_spd", 80))),
            image_url=c.get("image_url"),
            image_local=c.get("image_local"),
            passive=passive,
        )


@dataclass
class BattlePlayer:
    user_id: Optional[int]
    name: str
    elo: int
    fighters: List[BattleFighter]
    lang: str = "uz"
    active_idx: int = 0
    is_bot: bool = False
    message_id: Optional[int] = None
    chat_id: Optional[int] = None
    synergies: List[Dict[str, str]] = field(default_factory=list)
    total_damage: int = 0

    def __post_init__(self) -> None:
        self.synergies = detect_deck_synergy(self.fighters)
        for f in self.fighters:
            if f.passive == "start_shield":
                f.shield = int(round(f.max_hp * 0.15))

    @property
    def active(self) -> BattleFighter:
        return self.fighters[self.active_idx]

    def alive_indices(self) -> List[int]:
        return [i for i, f in enumerate(self.fighters) if f.alive]

    def alive_flags(self) -> List[bool]:
        return [f.alive for f in self.fighters]

    def has_alive(self) -> bool:
        return any(f.alive for f in self.fighters)

    def auto_next_alive(self) -> Optional[BattleFighter]:
        if self.active.alive:
            return self.active
        for i, f in enumerate(self.fighters):
            if f.alive:
                self.active_idx = i
                return f
        return None


@dataclass
class BattleSession:
    battle_id: str
    mode: str  # 'pve', 'pvp_ranked', 'pvp_live', 'tower'
    players: List[BattlePlayer]
    turn: int = 1
    active_side: int = 0
    finished: bool = False
    winner_side: Optional[int] = None
    events: List[Dict[str, Any]] = field(default_factory=list)
    full_log: List[Dict[str, Any]] = field(default_factory=list)
    tower_floor: Optional[int] = None

    def determine_initial_turn(self) -> None:
        s0 = self.players[0].active.spd
        s1 = self.players[1].active.spd
        if s1 > s0:
            self.active_side = 1
        elif s0 > s1:
            self.active_side = 0
        else:
            self.active_side = random.choice([0, 1])

    def get_mvp_fighter(self) -> BattleFighter:
        all_fighters = self.players[0].fighters + self.players[1].fighters
        return max(all_fighters, key=lambda f: (f.damage_dealt, f.alive, f.atk))

    def apply_action(self, side: int, action: str, switch_idx: Optional[int] = None) -> List[Dict[str, Any]]:
        if self.finished or side != self.active_side:
            return []

        me = self.players[side]
        opp = self.players[1 - side]
        actor = me.active
        target = opp.active
        round_events: List[Dict[str, Any]] = []

        # Clear previous defend state & trigger passive regen_5
        actor.defending = False
        if actor.alive and actor.passive == "regen_5" and actor.hp < actor.max_hp:
            heal = max(15, int(round(actor.max_hp * 0.03)))
            actual_heal = min(heal, actor.max_hp - actor.hp)
            if actual_heal > 0:
                actor.hp += actual_heal
                round_events.append({"type": "regen", "actor": actor.name, "heal": actual_heal})

        if actor.resting and action != "switch":
            actor.resting = False
            round_events.append({"type": "rest", "actor": actor.name})
        elif action == "switch" and switch_idx is not None:
            if 0 <= switch_idx < len(me.fighters) and switch_idx != me.active_idx and me.fighters[switch_idx].alive:
                actor.resting = False
                me.active_idx = switch_idx
                round_events.append({"type": "switch", "player": me.name, "card": me.active.name})
            else:
                return []
        elif action == "defend":
            actor.defending = True
            round_events.append({"type": "defend", "actor": actor.name})
        elif action in ("attack", "heavy"):
            is_heavy = action == "heavy"
            if is_heavy:
                actor.resting = True
            res = calc_damage(actor, target, heavy=is_heavy)
            if res["dodged"]:
                round_events.append({"type": "dodge", "actor": actor.name, "target": target.name})
            else:
                dmg = res["damage"]
                # Absorb with battle-start shield first
                shield_absorbed = 0
                if target.shield > 0:
                    shield_absorbed = min(target.shield, dmg)
                    target.shield -= shield_absorbed
                hp_dmg = max(0, dmg - shield_absorbed)
                target.hp = max(0, target.hp - hp_dmg)
                actor.damage_dealt += dmg
                me.total_damage += dmg
                round_events.append(
                    {
                        "type": "heavy" if is_heavy else "attack",
                        "actor": actor.name,
                        "target": target.name,
                        "dmg": dmg,
                        "crit": res["crit"],
                        "el_flag": res["el_flag"],
                        "blocked": res["blocked"] or shield_absorbed > 0,
                        "shredded": res["shredded"],
                    }
                )
                if not target.alive:
                    round_events.append({"type": "ko", "card": target.name})
                    next_f = opp.auto_next_alive()
                    if next_f is not None:
                        round_events.append({"type": "switch", "player": opp.name, "card": next_f.name})
                    else:
                        self.finished = True
                        self.winner_side = side

        self.full_log.extend(round_events)
        self.events = round_events[-4:]
        if not self.finished:
            self.active_side = 1 - side
            self.turn += 1
        return round_events

    def choose_bot_action(self, side: int) -> Tuple[str, Optional[int]]:
        me = self.players[side]
        opp = self.players[1 - side]
        actor = me.active
        if actor.resting:
            return "attack", None

        _, el_flag = element_multiplier(actor.element, opp.active.element)
        if el_flag == "weak" and actor.hp < actor.max_hp * 0.55:
            for idx in me.alive_indices():
                if idx != me.active_idx:
                    _, alt_flag = element_multiplier(me.fighters[idx].element, opp.active.element)
                    if alt_flag == "adv" and random.random() < 0.65:
                        return "switch", idx

        hp_ratio = actor.hp / max(1, actor.max_hp)
        roll = random.random()
        if hp_ratio < 0.35 and roll < 0.30:
            return "defend", None
        if opp.active.defending and roll < 0.25:
            return "defend", None
        if roll < 0.30:
            return "heavy", None
        return "attack", None


def build_bot_deck(player_deck: List[Dict[str, Any]], catalog_cards: List[Dict[str, Any]]) -> List[BattleFighter]:
    avg_stars = max(1, min(5, int(round(sum(int(c.get("stars", 1)) for c in player_deck) / max(1, len(player_deck))))))
    scale = random.uniform(0.84, 1.04)
    chosen = random.sample(catalog_cards, k=min(3, len(catalog_cards))) if catalog_cards else []
    while len(chosen) < 3:
        chosen.append(dict(random.choice(player_deck)))

    fighters: List[BattleFighter] = []
    for c in chosen[:3]:
        hp = max(250, int(round(int(c.get("base_hp", c.get("hp", 600))) * (1.2 ** (avg_stars - 1)) * scale)))
        atk = max(55, int(round(int(c.get("base_atk", c.get("atk", 120))) * (1.2 ** (avg_stars - 1)) * scale)))
        defense = max(40, int(round(int(c.get("base_def", c.get("def", 90))) * (1.2 ** (avg_stars - 1)) * scale)))
        spd = max(40, int(round(int(c.get("base_spd", c.get("spd", 90))) * (1.2 ** (avg_stars - 1)) * scale)))
        fighters.append(
            BattleFighter(
                name=str(c.get("name", "Bot Hero")),
                anime_title=str(c.get("anime_title", "Arena")),
                rarity=str(c.get("rarity", "common")),
                element=str(c.get("element", "fire")),
                char_class=str(c.get("char_class", "warrior")),
                stars=avg_stars,
                max_hp=hp,
                hp=hp,
                atk=atk,
                def_stat=defense,
                spd=spd,
                image_url=c.get("image_url"),
                image_local=c.get("image_local"),
                passive=infer_passive(str(c.get("rarity", "common")), str(c.get("char_class", "warrior"))),
            )
        )
    return fighters


class BattleManager:
    """In-memory active battle sessions tracker for fast interactive callbacks."""

    def __init__(self) -> None:
        self._sessions: Dict[str, BattleSession] = {}
        self._user_session: Dict[int, str] = {}

    def create_session(
        self,
        mode: str,
        p1: BattlePlayer,
        p2: BattlePlayer,
        *,
        tower_floor: Optional[int] = None,
    ) -> BattleSession:
        for p in (p1, p2):
            if p.user_id is not None and p.user_id in self._user_session:
                old_id = self._user_session.pop(p.user_id, None)
                if old_id:
                    self._sessions.pop(old_id, None)

        battle_id = uuid.uuid4().hex[:10]
        session = BattleSession(battle_id=battle_id, mode=mode, players=[p1, p2], tower_floor=tower_floor)
        session.determine_initial_turn()
        self._sessions[battle_id] = session
        for p in (p1, p2):
            if p.user_id is not None and not p.is_bot:
                self._user_session[p.user_id] = battle_id
        return session

    def get(self, battle_id: str) -> Optional[BattleSession]:
        return self._sessions.get(battle_id)

    def get_by_user(self, user_id: int) -> Optional[BattleSession]:
        bid = self._user_session.get(user_id)
        return self._sessions.get(bid) if bid else None

    def remove(self, battle_id: str) -> None:
        session = self._sessions.pop(battle_id, None)
        if session:
            for p in session.players:
                if p.user_id is not None and self._user_session.get(p.user_id) == battle_id:
                    self._user_session.pop(p.user_id, None)
