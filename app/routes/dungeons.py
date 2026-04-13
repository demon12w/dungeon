"""Dungeon catalog routes (read-only)."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.errors import DomainException, ErrorCode
from app.models.game import Dungeon
from app.schemas.game import DungeonDetailResponse, DungeonSummaryResponse, RoomResponse

router = APIRouter(prefix="/dungeons", tags=["dungeons"])


@router.get("", response_model=list[DungeonSummaryResponse])
async def list_dungeons(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Dungeon).order_by(Dungeon.recommended_level))
    return result.scalars().all()


@router.get("/{dungeon_id}", response_model=DungeonDetailResponse)
async def get_dungeon(dungeon_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Dungeon)
        .where(Dungeon.id == dungeon_id)
        .options(selectinload(Dungeon.rooms))
    )
    dungeon = result.scalar_one_or_none()
    if not dungeon:
        raise DomainException(ErrorCode.DUNGEON_NOT_FOUND)

    return DungeonDetailResponse(
        id=dungeon.id,
        name=dungeon.name,
        difficulty=dungeon.difficulty,
        room_count=dungeon.room_count,
        recommended_level=dungeon.recommended_level,
        rooms=[RoomResponse.model_validate(r) for r in dungeon.rooms],
    )
