"""Pydantic v2 schemas for game definition (static) data."""

import uuid

from pydantic import BaseModel


class CharacterClassResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    description: str
    base_hp: int
    base_mp: int
    base_atk: int
    base_def: int


class DungeonSummaryResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    difficulty: str
    room_count: int
    recommended_level: int


class DungeonDetailResponse(DungeonSummaryResponse):
    rooms: list["RoomResponse"]


class RoomResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    order_index: int
    room_type: str


class ItemResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    item_type: str
    slot: str | None
    stat_modifiers: dict | None
    stack_size: int
    buy_price: int
    sell_price: int
    description: str


class SkillResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    mp_cost: int
    cooldown: int
    effect_json: dict
    description: str
