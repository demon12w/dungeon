"""Inventory management: equip, unequip, drop."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.errors import DomainException, ErrorCode
from app.models.auth import User
from app.models.character import Character, Inventory, InventoryItem
from app.models.game import Item
from app.models.run import DungeonRun
from app.schemas.character import (
    DropRequest,
    EquipRequest,
    InventoryItemResponse,
    UnequipRequest,
)

router = APIRouter(tags=["inventory"])


async def _get_character_or_fail(db: AsyncSession, character_id: uuid.UUID, user: User) -> Character:
    char = await db.get(Character, character_id)
    if not char or char.user_id != user.id or char.status == "DELETED":
        raise DomainException(ErrorCode.CHARACTER_NOT_FOUND)
    return char


async def _check_not_in_run(db: AsyncSession, character_id: uuid.UUID):
    result = await db.execute(
        select(DungeonRun).where(
            DungeonRun.character_id == character_id,
            DungeonRun.state.in_(["WAITING", "IN_PROGRESS"]),
        )
    )
    if result.scalar_one_or_none():
        raise DomainException(ErrorCode.CHARACTER_IN_ACTIVE_RUN, "Cannot change equipment during a run")


@router.get("/characters/{character_id}/inventory", response_model=list[InventoryItemResponse])
async def get_inventory(
    character_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_character_or_fail(db, character_id, user)
    result = await db.execute(
        select(Inventory).where(Inventory.character_id == character_id)
    )
    inventory = result.scalar_one_or_none()
    if not inventory:
        return []

    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(InventoryItem)
        .where(InventoryItem.inventory_id == inventory.id)
        .options(selectinload(InventoryItem.item))
    )
    return result.scalars().all()


@router.post("/characters/{character_id}/inventory/equip")
async def equip_item(
    character_id: uuid.UUID,
    body: EquipRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    character = await _get_character_or_fail(db, character_id, user)
    await _check_not_in_run(db, character_id)

    inv_item = await db.get(InventoryItem, body.inventory_item_id)
    if not inv_item:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    inventory = await db.get(Inventory, inv_item.inventory_id)
    if not inventory or inventory.character_id != character_id:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    item = await db.get(Item, inv_item.item_id)
    if not item.slot:
        raise DomainException(ErrorCode.TARGET_INVALID, "This item cannot be equipped")

    # Unequip existing item in that slot
    result = await db.execute(
        select(InventoryItem).where(
            InventoryItem.inventory_id == inventory.id,
            InventoryItem.equipped_slot == item.slot,
        )
    )
    existing = result.scalar_one_or_none()
    if existing:
        # Remove stat mods from old item
        old_item = await db.get(Item, existing.item_id)
        if old_item and old_item.stat_modifiers:
            character.atk -= old_item.stat_modifiers.get("atk", 0)
            character.defn -= old_item.stat_modifiers.get("def", 0)
        existing.equipped_slot = None

    # Equip new item
    inv_item.equipped_slot = item.slot
    if item.stat_modifiers:
        character.atk += item.stat_modifiers.get("atk", 0)
        character.defn += item.stat_modifiers.get("def", 0)

    await db.commit()
    return {"message": f"Equipped {item.name} in {item.slot} slot"}


@router.post("/characters/{character_id}/inventory/unequip")
async def unequip_item(
    character_id: uuid.UUID,
    body: UnequipRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    character = await _get_character_or_fail(db, character_id, user)
    await _check_not_in_run(db, character_id)

    result = await db.execute(
        select(Inventory).where(Inventory.character_id == character_id)
    )
    inventory = result.scalar_one_or_none()
    if not inventory:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    result = await db.execute(
        select(InventoryItem).where(
            InventoryItem.inventory_id == inventory.id,
            InventoryItem.equipped_slot == body.slot,
        )
    )
    inv_item = result.scalar_one_or_none()
    if not inv_item:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND, f"Nothing equipped in {body.slot}")

    item = await db.get(Item, inv_item.item_id)
    inv_item.equipped_slot = None
    if item and item.stat_modifiers:
        character.atk -= item.stat_modifiers.get("atk", 0)
        character.defn -= item.stat_modifiers.get("def", 0)

    await db.commit()
    return {"message": f"Unequipped {body.slot}"}


@router.post("/characters/{character_id}/inventory/drop")
async def drop_item(
    character_id: uuid.UUID,
    body: DropRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _get_character_or_fail(db, character_id, user)

    inv_item = await db.get(InventoryItem, body.inventory_item_id)
    if not inv_item:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    inventory = await db.get(Inventory, inv_item.inventory_id)
    if not inventory or inventory.character_id != character_id:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    if body.quantity >= inv_item.quantity:
        await db.delete(inv_item)
    else:
        inv_item.quantity -= body.quantity

    await db.commit()
    return {"message": f"Dropped {body.quantity} item(s)"}
