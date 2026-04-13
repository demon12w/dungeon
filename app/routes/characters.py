"""Character CRUD routes."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_user
from app.errors import DomainException, ErrorCode
from app.models.auth import User
from app.models.character import Character, CharacterSkill, Inventory, InventoryItem
from app.models.game import CharacterClass, Skill
from app.models.run import DungeonRun
from app.schemas.character import (
    CharacterDetailResponse,
    CharacterResponse,
    CreateCharacterRequest,
    InventoryItemResponse,
)
from app.schemas.game import SkillResponse

router = APIRouter(prefix="/characters", tags=["characters"])


@router.post("", response_model=CharacterResponse, status_code=201)
async def create_character(
    body: CreateCharacterRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Validate class exists
    char_class = await db.get(CharacterClass, body.class_id)
    if not char_class:
        raise DomainException(ErrorCode.CLASS_NOT_FOUND, "Character class not found")

    # Check name uniqueness per user
    result = await db.execute(
        select(Character).where(
            Character.user_id == user.id,
            Character.name == body.name,
            Character.status != "DELETED",
        )
    )
    if result.scalar_one_or_none():
        raise DomainException(ErrorCode.CHARACTER_NAME_TAKEN, "You already have a character with that name")

    character = Character(
        user_id=user.id,
        class_id=body.class_id,
        name=body.name,
        hp=char_class.base_hp,
        max_hp=char_class.base_hp,
        mp=char_class.base_mp,
        max_mp=char_class.base_mp,
        atk=char_class.base_atk,
        defn=char_class.base_def,
        gold=50,  # starting gold
    )
    db.add(character)
    await db.flush()

    # Create inventory
    inventory = Inventory(character_id=character.id)
    db.add(inventory)

    # Grant starting skills for this class
    result = await db.execute(
        select(Skill).where(Skill.class_id == body.class_id)
    )
    skills = result.scalars().all()
    for skill in skills:
        db.add(CharacterSkill(character_id=character.id, skill_id=skill.id))

    await db.commit()
    await db.refresh(character)
    return character


@router.get("", response_model=list[CharacterResponse])
async def list_characters(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Character).where(
            Character.user_id == user.id,
            Character.status != "DELETED",
        ).order_by(Character.created_at.desc())
    )
    return result.scalars().all()


@router.get("/{character_id}", response_model=CharacterDetailResponse)
async def get_character(
    character_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Character)
        .where(Character.id == character_id, Character.user_id == user.id, Character.status != "DELETED")
        .options(
            selectinload(Character.character_skills).selectinload(CharacterSkill.skill),
            selectinload(Character.inventory).selectinload(Inventory.items).selectinload(InventoryItem.item),
        )
    )
    character = result.scalar_one_or_none()
    if not character:
        raise DomainException(ErrorCode.CHARACTER_NOT_FOUND)

    skills = [SkillResponse.model_validate(cs.skill) for cs in character.character_skills]
    inv_items = []
    if character.inventory:
        inv_items = [InventoryItemResponse.model_validate(ii) for ii in character.inventory.items]

    return CharacterDetailResponse(
        **CharacterResponse.model_validate(character).model_dump(),
        skills=skills,
        inventory_items=inv_items,
    )


@router.delete("/{character_id}", status_code=200)
async def delete_character(
    character_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    character = await db.get(Character, character_id)
    if not character or character.user_id != user.id or character.status == "DELETED":
        raise DomainException(ErrorCode.CHARACTER_NOT_FOUND)

    # Check no active run
    result = await db.execute(
        select(DungeonRun).where(
            DungeonRun.character_id == character_id,
            DungeonRun.state.in_(["WAITING", "IN_PROGRESS"]),
        )
    )
    if result.scalar_one_or_none():
        raise DomainException(ErrorCode.CHARACTER_IN_ACTIVE_RUN, "Cannot delete character with active run")

    character.status = "DELETED"
    await db.commit()
    return {"message": "Character deleted"}
