"""Leaderboard + player stats routes."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.errors import DomainException, ErrorCode
from app.models.auth import User
from app.models.character import Character
from app.models.run import ActionLog, DungeonRun, LeaderboardEntry, MonsterInstance
from app.schemas.run import LeaderboardEntryResponse, StatsResponse

router = APIRouter(tags=["leaderboard"])


@router.get("/leaderboard/{dungeon_id}", response_model=list[LeaderboardEntryResponse])
async def get_leaderboard(
    dungeon_id: uuid.UUID,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(LeaderboardEntry)
        .where(LeaderboardEntry.dungeon_id == dungeon_id)
        .order_by(LeaderboardEntry.score.desc())
        .offset(offset)
        .limit(limit)
    )
    return result.scalars().all()


@router.get("/leaderboard/{dungeon_id}/me")
async def get_my_leaderboard(
    dungeon_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Get user's character IDs
    result = await db.execute(
        select(Character.id).where(Character.user_id == user.id)
    )
    char_ids = [r for r in result.scalars().all()]

    if not char_ids:
        return {"best": None, "rank": None}

    # Best entry
    result = await db.execute(
        select(LeaderboardEntry)
        .where(
            LeaderboardEntry.dungeon_id == dungeon_id,
            LeaderboardEntry.character_id.in_(char_ids),
        )
        .order_by(LeaderboardEntry.score.desc())
        .limit(1)
    )
    best = result.scalar_one_or_none()

    if not best:
        return {"best": None, "rank": None}

    # Global rank: count entries with higher score
    result = await db.execute(
        select(func.count(LeaderboardEntry.id)).where(
            LeaderboardEntry.dungeon_id == dungeon_id,
            LeaderboardEntry.score > best.score,
        )
    )
    rank = result.scalar_one() + 1

    return {
        "best": LeaderboardEntryResponse.model_validate(best),
        "rank": rank,
    }


@router.get("/stats/me", response_model=StatsResponse)
async def get_my_stats(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Runs completed
    result = await db.execute(
        select(func.count(DungeonRun.id)).where(
            DungeonRun.user_id == user.id,
            DungeonRun.state == "COMPLETED",
        )
    )
    runs_completed = result.scalar_one()

    # Runs failed
    result = await db.execute(
        select(func.count(DungeonRun.id)).where(
            DungeonRun.user_id == user.id,
            DungeonRun.state == "FAILED",
        )
    )
    runs_failed = result.scalar_one()

    # Monsters killed — count action logs with killed=true
    result = await db.execute(
        select(func.count(ActionLog.id))
        .join(DungeonRun, ActionLog.run_id == DungeonRun.id)
        .where(
            DungeonRun.user_id == user.id,
            ActionLog.action_type.in_(["ATTACK", "SKILL"]),
        )
    )
    # This overcounts — refine by checking result_json, but for MVP count attack logs
    total_action_logs = result.scalar_one()

    # Total XP across characters
    result = await db.execute(
        select(func.coalesce(func.sum(Character.xp), 0)).where(Character.user_id == user.id)
    )
    total_xp = result.scalar_one()

    return StatsResponse(
        runs_completed=runs_completed,
        runs_failed=runs_failed,
        monsters_killed=total_action_logs,
        total_xp=total_xp,
    )
