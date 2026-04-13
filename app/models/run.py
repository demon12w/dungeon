"""Run state tables: dungeon_runs, run_rooms, monster_instances, turns, action_logs, applied_status_effects, run_loot."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class DungeonRun(Base):
    __tablename__ = "dungeon_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    character_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("characters.id"), nullable=False)
    dungeon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeons.id"), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="WAITING")
    current_room_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    seed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    character: Mapped["Character"] = relationship()  # noqa: F821
    dungeon: Mapped["Dungeon"] = relationship()  # noqa: F821
    run_rooms: Mapped[list["RunRoom"]] = relationship(back_populates="run", cascade="all, delete-orphan", order_by="RunRoom.order_index")
    monster_instances: Mapped[list["MonsterInstance"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    turns: Mapped[list["Turn"]] = relationship(back_populates="run", cascade="all, delete-orphan", order_by="Turn.turn_number")


class RunRoom(Base):
    __tablename__ = "run_rooms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeon_runs.id", ondelete="CASCADE"), nullable=False)
    room_template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id"), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    room_type: Mapped[str] = mapped_column(String(20), nullable=False)
    is_cleared: Mapped[bool] = mapped_column(Boolean, default=False)

    run: Mapped["DungeonRun"] = relationship(back_populates="run_rooms")


class MonsterInstance(Base):
    __tablename__ = "monster_instances"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeon_runs.id", ondelete="CASCADE"), nullable=False)
    run_room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("run_rooms.id", ondelete="CASCADE"), nullable=False)
    monster_template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("monsters.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    current_hp: Mapped[int] = mapped_column(Integer, nullable=False)
    max_hp: Mapped[int] = mapped_column(Integer, nullable=False)
    current_atk: Mapped[int] = mapped_column(Integer, nullable=False)
    current_def: Mapped[int] = mapped_column(Integer, nullable=False)
    xp_reward: Mapped[int] = mapped_column(Integer, nullable=False)
    # Stored for query perf; see spec §6.5 — partial index on is_alive makes turn-skip queries faster
    is_alive: Mapped[bool] = mapped_column(Boolean, default=True)

    run: Mapped["DungeonRun"] = relationship(back_populates="monster_instances")
    monster_template: Mapped["Monster"] = relationship()  # noqa: F821

    __table_args__ = (
        Index("ix_monster_instances_alive", "run_id", "run_room_id", postgresql_where=("is_alive = true")),
    )


class Turn(Base):
    __tablename__ = "turns"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeon_runs.id", ondelete="CASCADE"), nullable=False)
    turn_number: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_type: Mapped[str] = mapped_column(String(20), nullable=False)  # PLAYER / MONSTER
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)  # character_id or monster_instance_id
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    run: Mapped["DungeonRun"] = relationship(back_populates="turns")

    __table_args__ = (
        # Spec §3.2: never more than one PENDING turn per run
        Index("one_pending_turn_per_run", "run_id", unique=True, postgresql_where=("state = 'PENDING'")),
    )


class ActionLog(Base):
    __tablename__ = "action_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    turn_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeon_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    action_type: Mapped[str] = mapped_column(String(30), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    result_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppliedStatusEffect(Base):
    __tablename__ = "applied_status_effects"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeon_runs.id", ondelete="CASCADE"), nullable=False)
    target_type: Mapped[str] = mapped_column(String(20), nullable=False)  # character / monster_instance
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    effect_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("status_effect_types.id"), nullable=False)
    stacks: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    turns_remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    effect_type: Mapped["StatusEffectType"] = relationship()  # noqa: F821


class RunLoot(Base):
    __tablename__ = "run_loot"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeon_runs.id", ondelete="CASCADE"), nullable=False)
    run_room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("run_rooms.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_claimed: Mapped[bool] = mapped_column(Boolean, default=False)

    item: Mapped["Item"] = relationship()  # noqa: F821


class LeaderboardEntry(Base):
    __tablename__ = "leaderboard_entries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    character_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("characters.id"), nullable=False)
    dungeon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeons.id"), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dungeon_runs.id"), nullable=False, unique=True)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_leaderboard_dungeon_score", "dungeon_id", "score"),
    )


class ShopListing(Base):
    __tablename__ = "shop_listings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"), nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=-1)  # -1 = unlimited

    item: Mapped["Item"] = relationship()  # noqa: F821


class PurchaseLog(Base):
    __tablename__ = "purchase_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    character_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("characters.id"), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    total_price: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(10), nullable=False)  # BUY / SELL
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
