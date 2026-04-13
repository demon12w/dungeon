"""Action routes: attack, skill, item, defend, move, flee, loot claim."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.errors import DomainException, ErrorCode
from app.models.auth import User
from app.models.character import Inventory, InventoryItem
from app.models.run import DungeonRun, RunLoot
from app.schemas.run import (
    ActionResponse,
    AttackRequest,
    DefendRequest,
    FleeRequest,
    MoveRequest,
    SkillRequest,
    UseItemRequest,
)
from app.services.combat import (
    execute_attack,
    execute_defend,
    execute_flee,
    execute_item,
    execute_move,
    execute_skill,
)

router = APIRouter(tags=["actions"])


async def _action_response(db, log, run) -> ActionResponse:
    from app.routes.runs import _build_run_detail
    detail = await _build_run_detail(db, run)
    from app.schemas.run import ActionLogResponse
    return ActionResponse(
        message=log.action_type,
        log=ActionLogResponse.model_validate(log),
        run=detail,
    )


@router.post("/runs/{run_id}/actions/attack", response_model=ActionResponse)
async def attack(
    run_id: uuid.UUID,
    body: AttackRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    log, run = await execute_attack(db, run_id, user.id, body.turn_number, body.target_monster_instance_id)
    await db.commit()
    return await _action_response(db, log, run)


@router.post("/runs/{run_id}/actions/skill", response_model=ActionResponse)
async def use_skill(
    run_id: uuid.UUID,
    body: SkillRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    log, run = await execute_skill(db, run_id, user.id, body.turn_number, body.skill_id, body.target_id, body.target_type)
    await db.commit()
    return await _action_response(db, log, run)


@router.post("/runs/{run_id}/actions/item", response_model=ActionResponse)
async def use_item(
    run_id: uuid.UUID,
    body: UseItemRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    log, run = await execute_item(db, run_id, user.id, body.turn_number, body.inventory_item_id, body.target_id)
    await db.commit()
    return await _action_response(db, log, run)


@router.post("/runs/{run_id}/actions/defend", response_model=ActionResponse)
async def defend(
    run_id: uuid.UUID,
    body: DefendRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    log, run = await execute_defend(db, run_id, user.id, body.turn_number)
    await db.commit()
    return await _action_response(db, log, run)


@router.post("/runs/{run_id}/actions/move", response_model=ActionResponse)
async def move(
    run_id: uuid.UUID,
    body: MoveRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    log, run = await execute_move(db, run_id, user.id, body.turn_number)
    await db.commit()
    return await _action_response(db, log, run)


@router.post("/runs/{run_id}/actions/flee", response_model=ActionResponse)
async def flee(
    run_id: uuid.UUID,
    body: FleeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    log, run = await execute_flee(db, run_id, user.id, body.turn_number)
    await db.commit()
    return await _action_response(db, log, run)


@router.post("/runs/{run_id}/loot/{loot_id}/claim")
async def claim_loot(
    run_id: uuid.UUID,
    loot_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Claim pending loot — does not consume a turn."""
    run = await db.get(DungeonRun, run_id)
    if not run or run.user_id != user.id:
        raise DomainException(ErrorCode.RUN_NOT_FOUND)
    if run.state != "IN_PROGRESS":
        raise DomainException(ErrorCode.RUN_NOT_ACTIVE)

    loot = await db.get(RunLoot, loot_id)
    if not loot or loot.run_id != run_id or loot.is_claimed:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND, "Loot not found or already claimed")

    # Add to character inventory
    from sqlalchemy import select
    result = await db.execute(
        select(Inventory).where(Inventory.character_id == run.character_id)
    )
    inventory = result.scalar_one_or_none()
    if not inventory:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND, "No inventory found")

    # Check if item already in inventory (stack)
    result = await db.execute(
        select(InventoryItem).where(
            InventoryItem.inventory_id == inventory.id,
            InventoryItem.item_id == loot.item_id,
            InventoryItem.equipped_slot == None,
        )
    )
    existing = result.scalar_one_or_none()
    if existing:
        existing.quantity += loot.quantity
    else:
        db.add(InventoryItem(
            inventory_id=inventory.id,
            item_id=loot.item_id,
            quantity=loot.quantity,
        ))

    loot.is_claimed = True
    await db.commit()

    return {"message": "Loot claimed", "item_id": str(loot.item_id), "quantity": loot.quantity}
