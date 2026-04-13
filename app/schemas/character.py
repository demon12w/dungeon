"""Pydantic v2 schemas for characters + inventory."""

import uuid

from pydantic import BaseModel, Field

from app.schemas.game import ItemResponse, SkillResponse


class CreateCharacterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    class_id: uuid.UUID


class CharacterResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    class_id: uuid.UUID
    level: int
    xp: int
    hp: int
    max_hp: int
    mp: int
    max_mp: int
    atk: int
    defn: int
    gold: int
    status: str


class CharacterDetailResponse(CharacterResponse):
    skills: list[SkillResponse] = []
    inventory_items: list["InventoryItemResponse"] = []


class InventoryItemResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    item: ItemResponse
    quantity: int
    equipped_slot: str | None


class EquipRequest(BaseModel):
    inventory_item_id: uuid.UUID


class UnequipRequest(BaseModel):
    slot: str


class DropRequest(BaseModel):
    inventory_item_id: uuid.UUID
    quantity: int = Field(ge=1)
