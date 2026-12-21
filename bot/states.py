from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class MarketStates(StatesGroup):
    waiting_price = State()


class TradeStates(StatesGroup):
    waiting_coins = State()
    waiting_gems = State()


class AuctionStates(StatesGroup):
    waiting_start_price = State()
    waiting_bid = State()


class AdminStates(StatesGroup):
    editing_rates = State()
    editing_commission = State()
    lookup_user = State()
    give_coins_amount = State()
    give_gems_amount = State()
    give_card_search = State()
    broadcast_content = State()
    broadcast_button = State()
    add_card = State()
    jikan_count = State()
    create_banner = State()
    create_promo = State()
