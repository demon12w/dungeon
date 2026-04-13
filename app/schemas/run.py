"""Pydantic v2 schemas for runs and actions."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class CreateRunRequest(BaseModel):
    character_id: uuid.UUID
    dungeon_id: uuid.UUID


class RunResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    character_id: uuid.UUID
    dungeon_id: uuid.UUID
    state: str
    current_room_index: int
    started_at: datetime
    ended_at: datetime | None


class RunDetailResponse(RunResponse):
    character_hp: int = 0
    character_max_hp: int = 0
    monsters: list["MonsterInstanceResponse"] = []
    current_turn: "TurnResponse | None" = None
    recent_logs: list["ActionLogResponse"] = []


class MonsterInstanceResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    current_hp: int
    max_hp: int
    current_atk: int
    current_def: int
    is_alive: bool


class TurnResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    turn_number: int
    actor_type: str
    actor_id: uuid.UUID
    state: str


class ActionLogResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    action_type: str
    payload_json: dict
    result_json: dict
    created_at: datetime


# ── Action requests ──

class AttackRequest(BaseModel):
    turn_number: int
    target_monster_instance_id: uuid.UUID


class SkillRequest(BaseModel):
    turn_number: int
    skill_id: uuid.UUID
    target_id: uuid.UUID
    target_type: str = "monster"  # monster / character


class UseItemRequest(BaseModel):
    turn_number: int
    inventory_item_id: uuid.UUID
    target_id: uuid.UUID | None = None


class DefendRequest(BaseModel):
    turn_number: int


class MoveRequest(BaseModel):
    turn_number: int


class FleeRequest(BaseModel):
    turn_number: int


class ActionResponse(BaseModel):
    message: str
    log: ActionLogResponse
    run: RunDetailResponse


class LootClaimRequest(BaseModel):
    pass  # no body needed, loot_id is in path


class ShopBuyRequest(BaseModel):
    listing_id: uuid.UUID
    quantity: int = Field(ge=1, default=1)


class ShopSellRequest(BaseModel):
    inventory_item_id: uuid.UUID
    quantity: int = Field(ge=1, default=1)


class ShopListingResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    item: "ItemBasicResponse"
    price: int
    stock: int


class ItemBasicResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    item_type: str
    description: str


class LeaderboardEntryResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    character_id: uuid.UUID
    score: int
    duration_seconds: int
    completed_at: datetime


class StatsResponse(BaseModel):
    runs_completed: int
    runs_failed: int
    monsters_killed: int
    total_xp: int
