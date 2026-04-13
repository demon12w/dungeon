"""Per-user game state: characters, skills, inventory."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Character(Base):
    __tablename__ = "characters"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    class_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("character_classes.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    xp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    hp: Mapped[int] = mapped_column(Integer, nullable=False)
    max_hp: Mapped[int] = mapped_column(Integer, nullable=False)
    mp: Mapped[int] = mapped_column(Integer, nullable=False)
    max_mp: Mapped[int] = mapped_column(Integer, nullable=False)
    atk: Mapped[int] = mapped_column(Integer, nullable=False)
    defn: Mapped[int] = mapped_column(Integer, nullable=False)  # "def" is reserved in Python
    gold: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="characters")  # noqa: F821
    character_class: Mapped["CharacterClass"] = relationship()  # noqa: F821
    character_skills: Mapped[list["CharacterSkill"]] = relationship(back_populates="character", cascade="all, delete-orphan")
    inventory: Mapped["Inventory | None"] = relationship(back_populates="character", uselist=False, cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_character_user_name"),
    )


class CharacterSkill(Base):
    __tablename__ = "character_skills"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    character_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), nullable=False)
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id"), nullable=False)
    cooldown_remaining: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    character: Mapped["Character"] = relationship(back_populates="character_skills")
    skill: Mapped["Skill"] = relationship()  # noqa: F821

    __table_args__ = (
        UniqueConstraint("character_id", "skill_id", name="uq_character_skill"),
    )


class Inventory(Base):
    __tablename__ = "inventories"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    character_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), unique=True, nullable=False)

    character: Mapped["Character"] = relationship(back_populates="inventory")
    items: Mapped[list["InventoryItem"]] = relationship(back_populates="inventory", cascade="all, delete-orphan")


class InventoryItem(Base):
    __tablename__ = "inventory_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    inventory_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventories.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    equipped_slot: Mapped[str | None] = mapped_column(String(20), nullable=True)

    inventory: Mapped["Inventory"] = relationship(back_populates="items")
    item: Mapped["Item"] = relationship()  # noqa: F821
