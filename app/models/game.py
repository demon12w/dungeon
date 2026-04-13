"""Game definition (static/template) tables. Seeded, not user-generated."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class CharacterClass(Base):
    __tablename__ = "character_classes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    base_hp: Mapped[int] = mapped_column(Integer, nullable=False)
    base_mp: Mapped[int] = mapped_column(Integer, nullable=False)
    base_atk: Mapped[int] = mapped_column(Integer, nullable=False)
    base_def: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Dungeon(Base):
    __tablename__ = "dungeons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(20), nullable=False, default="NORMAL")
    room_count: Mapped[int] = mapped_column(Integer, nullable=False)
    recommended_level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    rooms: Mapped[list["Room"]] = relationship(back_populates="dungeon", cascade="all, delete-orphan", order_by="Room.order_index")


class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dungeon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeons.id", ondelete="CASCADE"), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    room_type: Mapped[str] = mapped_column(String(20), nullable=False)  # combat/treasure/rest/boss
    monster_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list of monster template IDs for this room

    dungeon: Mapped["Dungeon"] = relationship(back_populates="rooms")


class Monster(Base):
    __tablename__ = "monsters"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    base_hp: Mapped[int] = mapped_column(Integer, nullable=False)
    base_atk: Mapped[int] = mapped_column(Integer, nullable=False)
    base_def: Mapped[int] = mapped_column(Integer, nullable=False)
    xp_reward: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    loot_table_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("loot_tables.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LootTable(Base):
    __tablename__ = "loot_tables"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)

    entries: Mapped[list["LootTableEntry"]] = relationship(back_populates="loot_table", cascade="all, delete-orphan")


class LootTableEntry(Base):
    __tablename__ = "loot_table_entries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    loot_table_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("loot_tables.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"), nullable=False)
    drop_chance: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    min_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    loot_table: Mapped["LootTable"] = relationship(back_populates="entries")
    item: Mapped["Item"] = relationship()


class Item(Base):
    __tablename__ = "items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    item_type: Mapped[str] = mapped_column(String(20), nullable=False)  # weapon/armor/consumable
    slot: Mapped[str | None] = mapped_column(String(20), nullable=True)  # head/body/weapon/shield/ring or None for consumables
    stat_modifiers: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # {"atk": 5, "def": 2}
    stack_size: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    buy_price: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sell_price: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Skill(Base):
    __tablename__ = "skills"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    class_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("character_classes.id"), nullable=True)
    mp_cost: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cooldown: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # turns
    effect_json: Mapped[dict] = mapped_column(JSONB, nullable=False)  # {"type": "damage", "base": 20} or {"type": "heal", "base": 15}
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StatusEffectType(Base):
    __tablename__ = "status_effect_types"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)  # poison/stun/regen/atk_buff/def_buff
    tick_effect_json: Mapped[dict] = mapped_column(JSONB, nullable=False)  # {"type": "damage", "amount": 5} or {"type": "skip_turn"}
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
