"""Shop routes: list, buy, sell."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_user
from app.errors import DomainException, ErrorCode
from app.models.auth import User
from app.models.character import Character, Inventory, InventoryItem
from app.models.game import Item
from app.models.run import PurchaseLog, ShopListing
from app.schemas.run import ShopBuyRequest, ShopListingResponse, ShopSellRequest

router = APIRouter(prefix="/shop", tags=["shop"])


@router.get("", response_model=list[ShopListingResponse])
async def list_shop(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(ShopListing).options(selectinload(ShopListing.item))
    )
    return result.scalars().all()


@router.post("/buy")
async def buy_item(
    body: ShopBuyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    listing = await db.get(ShopListing, body.listing_id)
    if not listing:
        raise DomainException(ErrorCode.LISTING_NOT_FOUND)

    if listing.stock != -1 and listing.stock < body.quantity:
        raise DomainException(ErrorCode.OUT_OF_STOCK)

    total_price = listing.price * body.quantity

    # Need a character_id — use query param or pick first active character
    # For simplicity: find user's first active character
    result = await db.execute(
        select(Character).where(
            Character.user_id == user.id,
            Character.status == "ACTIVE",
        ).limit(1)
    )
    character = result.scalar_one_or_none()
    if not character:
        raise DomainException(ErrorCode.CHARACTER_NOT_FOUND, "No active character")

    if character.gold < total_price:
        raise DomainException(ErrorCode.INSUFFICIENT_GOLD, f"Need {total_price} gold, have {character.gold}")

    # Transaction: deduct gold, decrement stock, add to inventory
    character.gold -= total_price

    if listing.stock != -1:
        listing.stock -= body.quantity

    # Add to inventory
    result = await db.execute(
        select(Inventory).where(Inventory.character_id == character.id)
    )
    inventory = result.scalar_one_or_none()
    if not inventory:
        inventory = Inventory(character_id=character.id)
        db.add(inventory)
        await db.flush()

    # Stack check
    result = await db.execute(
        select(InventoryItem).where(
            InventoryItem.inventory_id == inventory.id,
            InventoryItem.item_id == listing.item_id,
            InventoryItem.equipped_slot == None,
        )
    )
    existing = result.scalar_one_or_none()
    if existing:
        existing.quantity += body.quantity
    else:
        db.add(InventoryItem(
            inventory_id=inventory.id,
            item_id=listing.item_id,
            quantity=body.quantity,
        ))

    # Purchase log (append-only)
    db.add(PurchaseLog(
        user_id=user.id,
        character_id=character.id,
        item_id=listing.item_id,
        quantity=body.quantity,
        total_price=total_price,
        action="BUY",
    ))

    await db.commit()
    return {"message": f"Bought {body.quantity} item(s) for {total_price} gold", "gold": character.gold}


@router.post("/sell")
async def sell_item(
    body: ShopSellRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    inv_item = await db.get(InventoryItem, body.inventory_item_id)
    if not inv_item:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    inventory = await db.get(Inventory, inv_item.inventory_id)
    if not inventory:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    character = await db.get(Character, inventory.character_id)
    if not character or character.user_id != user.id:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    if inv_item.equipped_slot:
        raise DomainException(ErrorCode.TARGET_INVALID, "Unequip item before selling")

    if body.quantity > inv_item.quantity:
        raise DomainException(ErrorCode.TARGET_INVALID, f"Only have {inv_item.quantity}")

    item = await db.get(Item, inv_item.item_id)
    total_price = item.sell_price * body.quantity

    character.gold += total_price

    if body.quantity >= inv_item.quantity:
        await db.delete(inv_item)
    else:
        inv_item.quantity -= body.quantity

    db.add(PurchaseLog(
        user_id=user.id,
        character_id=character.id,
        item_id=item.id,
        quantity=body.quantity,
        total_price=total_price,
        action="SELL",
    ))

    await db.commit()
    return {"message": f"Sold {body.quantity} item(s) for {total_price} gold", "gold": character.gold}
