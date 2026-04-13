"""Idempotent seed script. Populates all static/template game data."""

import asyncio
import json
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_maker, engine, Base
from app.models.game import (
    CharacterClass,
    Dungeon,
    Item,
    LootTable,
    LootTableEntry,
    Monster,
    Room,
    Skill,
    StatusEffectType,
)
from app.models.run import ShopListing

# ── Character Classes ──

CLASSES = [
    {"name": "Warrior", "description": "Heavy melee fighter with high HP and defense.", "base_hp": 120, "base_mp": 20, "base_atk": 15, "base_def": 12},
    {"name": "Mage", "description": "Arcane caster with powerful spells but fragile body.", "base_hp": 70, "base_mp": 80, "base_atk": 8, "base_def": 5},
    {"name": "Rogue", "description": "Fast and deadly. High attack, low defense.", "base_hp": 90, "base_mp": 40, "base_atk": 18, "base_def": 7},
]

# ── Items ──

ITEMS = [
    {"name": "Iron Sword", "item_type": "weapon", "slot": "weapon", "stat_modifiers": {"atk": 5}, "buy_price": 100, "sell_price": 50, "description": "A sturdy iron blade."},
    {"name": "Iron Shield", "item_type": "armor", "slot": "shield", "stat_modifiers": {"def": 4}, "buy_price": 80, "sell_price": 40, "description": "Basic iron shield."},
    {"name": "Leather Armor", "item_type": "armor", "slot": "body", "stat_modifiers": {"def": 3}, "buy_price": 60, "sell_price": 30, "description": "Light leather armor."},
    {"name": "Steel Sword", "item_type": "weapon", "slot": "weapon", "stat_modifiers": {"atk": 10}, "buy_price": 300, "sell_price": 150, "description": "A fine steel blade."},
    {"name": "Steel Plate", "item_type": "armor", "slot": "body", "stat_modifiers": {"def": 8, "atk": -1}, "buy_price": 400, "sell_price": 200, "description": "Heavy steel plate armor."},
    {"name": "Health Potion", "item_type": "consumable", "slot": None, "stat_modifiers": {"heal": 30}, "stack_size": 10, "buy_price": 25, "sell_price": 10, "description": "Restores 30 HP."},
    {"name": "Mana Potion", "item_type": "consumable", "slot": None, "stat_modifiers": {"mp_restore": 20}, "stack_size": 10, "buy_price": 30, "sell_price": 12, "description": "Restores 20 MP."},
    {"name": "Mystic Staff", "item_type": "weapon", "slot": "weapon", "stat_modifiers": {"atk": 3, "mp_max": 20}, "buy_price": 250, "sell_price": 120, "description": "A staff humming with arcane energy."},
    {"name": "Shadow Dagger", "item_type": "weapon", "slot": "weapon", "stat_modifiers": {"atk": 8}, "buy_price": 200, "sell_price": 100, "description": "A dagger that strikes from the shadows."},
    {"name": "Ring of Vitality", "item_type": "armor", "slot": "ring", "stat_modifiers": {"hp_max": 20}, "buy_price": 150, "sell_price": 75, "description": "Grants the wearer extra vitality."},
]

# ── Monsters ──

MONSTERS = [
    {"name": "Goblin", "base_hp": 30, "base_atk": 8, "base_def": 3, "xp_reward": 15},
    {"name": "Skeleton", "base_hp": 40, "base_atk": 10, "base_def": 5, "xp_reward": 20},
    {"name": "Slime", "base_hp": 20, "base_atk": 5, "base_def": 2, "xp_reward": 10},
    {"name": "Orc Warrior", "base_hp": 70, "base_atk": 14, "base_def": 8, "xp_reward": 35},
    {"name": "Dark Mage", "base_hp": 45, "base_atk": 16, "base_def": 4, "xp_reward": 40},
    {"name": "Cave Troll", "base_hp": 120, "base_atk": 18, "base_def": 12, "xp_reward": 60},
    {"name": "Dragon Whelp", "base_hp": 200, "base_atk": 25, "base_def": 15, "xp_reward": 100},
]

# ── Status Effect Types ──

STATUS_EFFECTS = [
    {"name": "poison", "tick_effect_json": {"type": "damage", "amount": 5}, "description": "Deals 5 damage per turn."},
    {"name": "stun", "tick_effect_json": {"type": "skip_turn"}, "description": "Target skips next turn."},
    {"name": "regen", "tick_effect_json": {"type": "heal", "amount": 8}, "description": "Restores 8 HP per turn."},
    {"name": "atk_buff", "tick_effect_json": {"type": "stat_mod", "stat": "atk", "amount": 5}, "description": "Increases ATK by 5."},
    {"name": "def_buff", "tick_effect_json": {"type": "stat_mod", "stat": "def", "amount": 5}, "description": "Increases DEF by 5."},
    {"name": "defending", "tick_effect_json": {"type": "damage_reduction", "factor": 0.5}, "description": "Incoming damage halved."},
]

# ── Skills ──

SKILLS = [
    {"name": "Power Strike", "class_restriction": "Warrior", "mp_cost": 10, "cooldown": 2, "effect_json": {"type": "damage", "base": 25, "scaling": "atk"}, "description": "A powerful overhead strike."},
    {"name": "Shield Bash", "class_restriction": "Warrior", "mp_cost": 8, "cooldown": 3, "effect_json": {"type": "damage", "base": 10, "status": "stun", "duration": 1}, "description": "Bash with shield, chance to stun."},
    {"name": "Fireball", "class_restriction": "Mage", "mp_cost": 20, "cooldown": 2, "effect_json": {"type": "damage", "base": 35, "scaling": "atk"}, "description": "Hurl a ball of fire."},
    {"name": "Heal", "class_restriction": "Mage", "mp_cost": 15, "cooldown": 1, "effect_json": {"type": "heal", "base": 25}, "description": "Restore HP to target."},
    {"name": "Poison Blade", "class_restriction": "Rogue", "mp_cost": 12, "cooldown": 3, "effect_json": {"type": "damage", "base": 15, "status": "poison", "duration": 3}, "description": "Strike with a poisoned blade."},
    {"name": "Backstab", "class_restriction": "Rogue", "mp_cost": 15, "cooldown": 2, "effect_json": {"type": "damage", "base": 30, "scaling": "atk", "crit_bonus": 0.25}, "description": "Strike from behind for massive damage."},
]

# ── Dungeons & Rooms ──

DUNGEONS = [
    {
        "name": "Goblin Cave",
        "difficulty": "EASY",
        "recommended_level": 1,
        "rooms": [
            {"order_index": 0, "room_type": "combat", "monsters": ["Slime"]},
            {"order_index": 1, "room_type": "combat", "monsters": ["Goblin", "Goblin"]},
            {"order_index": 2, "room_type": "treasure"},
            {"order_index": 3, "room_type": "combat", "monsters": ["Goblin", "Skeleton"]},
            {"order_index": 4, "room_type": "boss", "monsters": ["Orc Warrior"]},
        ],
    },
    {
        "name": "Shadow Crypt",
        "difficulty": "NORMAL",
        "recommended_level": 3,
        "rooms": [
            {"order_index": 0, "room_type": "combat", "monsters": ["Skeleton", "Skeleton"]},
            {"order_index": 1, "room_type": "rest"},
            {"order_index": 2, "room_type": "combat", "monsters": ["Dark Mage"]},
            {"order_index": 3, "room_type": "combat", "monsters": ["Orc Warrior", "Skeleton"]},
            {"order_index": 4, "room_type": "treasure"},
            {"order_index": 5, "room_type": "combat", "monsters": ["Dark Mage", "Dark Mage"]},
            {"order_index": 6, "room_type": "boss", "monsters": ["Cave Troll"]},
        ],
    },
    {
        "name": "Dragon's Lair",
        "difficulty": "HARD",
        "recommended_level": 5,
        "rooms": [
            {"order_index": 0, "room_type": "combat", "monsters": ["Orc Warrior", "Orc Warrior"]},
            {"order_index": 1, "room_type": "combat", "monsters": ["Cave Troll"]},
            {"order_index": 2, "room_type": "rest"},
            {"order_index": 3, "room_type": "combat", "monsters": ["Dark Mage", "Cave Troll"]},
            {"order_index": 4, "room_type": "treasure"},
            {"order_index": 5, "room_type": "combat", "monsters": ["Cave Troll", "Dark Mage", "Orc Warrior"]},
            {"order_index": 6, "room_type": "boss", "monsters": ["Dragon Whelp"]},
        ],
    },
]


async def upsert_by_name(session: AsyncSession, model, data: dict):
    """Insert or update a row keyed by `name`."""
    result = await session.execute(select(model).where(model.name == data["name"]))
    existing = result.scalar_one_or_none()
    if existing:
        for k, v in data.items():
            setattr(existing, k, v)
        return existing
    obj = model(**data)
    session.add(obj)
    return obj


async def seed():
    async with async_session_maker() as session:
        async with session.begin():
            # Classes
            class_map = {}
            for c in CLASSES:
                obj = await upsert_by_name(session, CharacterClass, c)
                await session.flush()
                class_map[c["name"]] = obj.id

            # Items
            item_map = {}
            for i in ITEMS:
                obj = await upsert_by_name(session, Item, i)
                await session.flush()
                item_map[i["name"]] = obj.id

            # Loot tables
            loot_tables = {}
            for mt in MONSTERS:
                lt_name = f"{mt['name']}_loot"
                lt = await upsert_by_name(session, LootTable, {"name": lt_name})
                await session.flush()
                loot_tables[mt["name"]] = lt.id

            # Monsters (with loot table FK)
            monster_map = {}
            for m in MONSTERS:
                m_data = {**m, "loot_table_id": loot_tables[m["name"]]}
                obj = await upsert_by_name(session, Monster, m_data)
                await session.flush()
                monster_map[m["name"]] = obj.id

            # Loot table entries — each monster drops Health Potion + a random weapon
            for mname, lt_id in loot_tables.items():
                # Check if entries exist
                result = await session.execute(
                    select(LootTableEntry).where(LootTableEntry.loot_table_id == lt_id)
                )
                if not result.scalars().first():
                    session.add(LootTableEntry(
                        loot_table_id=lt_id,
                        item_id=item_map["Health Potion"],
                        drop_chance=0.5,
                        min_qty=1, max_qty=2,
                    ))

            # Status effects
            for se in STATUS_EFFECTS:
                await upsert_by_name(session, StatusEffectType, se)

            # Skills (need class_id lookup)
            for sk in SKILLS:
                sk_data = {
                    "name": sk["name"],
                    "class_id": class_map.get(sk["class_restriction"]),
                    "mp_cost": sk["mp_cost"],
                    "cooldown": sk["cooldown"],
                    "effect_json": sk["effect_json"],
                    "description": sk["description"],
                }
                await upsert_by_name(session, Skill, sk_data)

            # Dungeons & rooms
            for d in DUNGEONS:
                rooms = d.pop("rooms")
                d_data = {**d, "room_count": len(rooms)}
                dun = await upsert_by_name(session, Dungeon, d_data)
                await session.flush()

                for r in rooms:
                    monster_names = r.pop("monsters", [])
                    monster_ids = [str(monster_map[mn]) for mn in monster_names]
                    r_data = {
                        "dungeon_id": dun.id,
                        "order_index": r["order_index"],
                        "room_type": r["room_type"],
                        "monster_ids_json": json.dumps(monster_ids) if monster_ids else None,
                    }
                    # Check existing
                    result = await session.execute(
                        select(Room).where(
                            Room.dungeon_id == dun.id,
                            Room.order_index == r["order_index"],
                        )
                    )
                    existing = result.scalar_one_or_none()
                    if existing:
                        for k, v in r_data.items():
                            setattr(existing, k, v)
                    else:
                        session.add(Room(**r_data))

            # Shop listings
            shop_items = ["Iron Sword", "Iron Shield", "Leather Armor", "Health Potion", "Mana Potion", "Steel Sword", "Steel Plate", "Mystic Staff", "Shadow Dagger", "Ring of Vitality"]
            for item_name in shop_items:
                iid = item_map[item_name]
                item_obj = await session.get(Item, iid)
                result = await session.execute(
                    select(ShopListing).where(ShopListing.item_id == iid)
                )
                if not result.scalar_one_or_none():
                    session.add(ShopListing(
                        item_id=iid,
                        price=item_obj.buy_price,
                        stock=-1,
                    ))

    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
