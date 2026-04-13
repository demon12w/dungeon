"""Run routes: create, get, list, abandon, action log."""

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_user
from app.errors import DomainException, ErrorCode
from app.models.auth import User
from app.models.character import Character
from app.models.game import Dungeon, Room, Monster as MonsterTemplate
from app.models.run import (
    ActionLog,
    DungeonRun,
    MonsterInstance,
    RunRoom,
    Turn,
)
from app.schemas.run import (
    ActionLogResponse,
    CreateRunRequest,
    MonsterInstanceResponse,
    RunDetailResponse,
    RunResponse,
    TurnResponse,
)

router = APIRouter(prefix="/runs", tags=["runs"])


async def _build_run_detail(db: AsyncSession, run: DungeonRun) -> RunDetailResponse:
    """Build full run detail response."""
    character = await db.get(Character, run.character_id)

    # Alive monsters in current room
    result = await db.execute(
        select(RunRoom).where(
            RunRoom.run_id == run.id,
            RunRoom.order_index == run.current_room_index,
        )
    )
    current_room = result.scalar_one_or_none()

    monsters = []
    if current_room:
        result = await db.execute(
            select(MonsterInstance).where(
                MonsterInstance.run_room_id == current_room.id,
            )
        )
        monsters = [MonsterInstanceResponse.model_validate(m) for m in result.scalars().all()]

    # Current pending turn
    result = await db.execute(
        select(Turn).where(Turn.run_id == run.id, Turn.state == "PENDING")
    )
    pending_turn = result.scalar_one_or_none()
    turn_resp = TurnResponse.model_validate(pending_turn) if pending_turn else None

    # Last 10 action logs
    result = await db.execute(
        select(ActionLog)
        .where(ActionLog.run_id == run.id)
        .order_by(ActionLog.created_at.desc())
        .limit(10)
    )
    logs = [ActionLogResponse.model_validate(l) for l in result.scalars().all()]

    return RunDetailResponse(
        id=run.id,
        character_id=run.character_id,
        dungeon_id=run.dungeon_id,
        state=run.state,
        current_room_index=run.current_room_index,
        started_at=run.started_at,
        ended_at=run.ended_at,
        character_hp=character.hp if character else 0,
        character_max_hp=character.max_hp if character else 0,
        monsters=monsters,
        current_turn=turn_resp,
        recent_logs=logs,
    )


@router.post("", response_model=RunDetailResponse, status_code=201)
async def create_run(
    body: CreateRunRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Validate character belongs to user
    character = await db.get(Character, body.character_id)
    if not character or character.user_id != user.id or character.status != "ACTIVE":
        raise DomainException(ErrorCode.CHARACTER_NOT_FOUND)

    # Check no active run for this character
    result = await db.execute(
        select(DungeonRun).where(
            DungeonRun.character_id == body.character_id,
            DungeonRun.state.in_(["WAITING", "IN_PROGRESS"]),
        )
    )
    if result.scalar_one_or_none():
        raise DomainException(ErrorCode.ALREADY_IN_RUN, "Character already has an active run")

    # Validate dungeon
    dungeon = await db.get(Dungeon, body.dungeon_id)
    if not dungeon:
        raise DomainException(ErrorCode.DUNGEON_NOT_FOUND)

    # Create run
    import random
    run = DungeonRun(
        user_id=user.id,
        character_id=body.character_id,
        dungeon_id=body.dungeon_id,
        state="IN_PROGRESS",
        seed=random.randint(0, 2**31),
    )
    db.add(run)
    await db.flush()

    # Snapshot rooms from template
    result = await db.execute(
        select(Room).where(Room.dungeon_id == dungeon.id).order_by(Room.order_index)
    )
    template_rooms = result.scalars().all()

    run_rooms = []
    for tr in template_rooms:
        rr = RunRoom(
            run_id=run.id,
            room_template_id=tr.id,
            order_index=tr.order_index,
            room_type=tr.room_type,
        )
        db.add(rr)
        run_rooms.append((rr, tr))
    await db.flush()

    # Spawn monsters for the first room
    first_rr, first_tr = run_rooms[0]
    if first_tr.monster_ids_json:
        monster_ids = json.loads(first_tr.monster_ids_json)
        for mid_str in monster_ids:
            mid = uuid.UUID(mid_str)
            template = await db.get(MonsterTemplate, mid)
            if template:
                db.add(MonsterInstance(
                    run_id=run.id,
                    run_room_id=first_rr.id,
                    monster_template_id=template.id,
                    name=template.name,
                    current_hp=template.base_hp,
                    max_hp=template.base_hp,
                    current_atk=template.base_atk,
                    current_def=template.base_def,
                    xp_reward=template.xp_reward,
                ))

    # Create first player turn
    db.add(Turn(
        run_id=run.id,
        turn_number=1,
        actor_type="PLAYER",
        actor_id=character.id,
    ))

    # Heal character to full for run start
    character.hp = character.max_hp
    character.mp = character.max_mp

    await db.commit()
    await db.refresh(run)

    return await _build_run_detail(db, run)


@router.get("", response_model=list[RunResponse])
async def list_runs(
    state: str | None = Query(None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = select(DungeonRun).where(DungeonRun.user_id == user.id)
    if state:
        query = query.where(DungeonRun.state == state.upper())
    query = query.order_by(DungeonRun.started_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/{run_id}", response_model=RunDetailResponse)
async def get_run(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    run = await db.get(DungeonRun, run_id)
    if not run or run.user_id != user.id:
        raise DomainException(ErrorCode.RUN_NOT_FOUND)
    return await _build_run_detail(db, run)


@router.post("/{run_id}/abandon", response_model=RunResponse)
async def abandon_run(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(DungeonRun)
        .where(DungeonRun.id == run_id, DungeonRun.user_id == user.id)
        .with_for_update()
    )
    run = result.scalar_one_or_none()
    if not run:
        raise DomainException(ErrorCode.RUN_NOT_FOUND)
    if run.state not in ("WAITING", "IN_PROGRESS"):
        raise DomainException(ErrorCode.RUN_NOT_ACTIVE)

    run.state = "FAILED"
    run.ended_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(run)
    return run


@router.get("/{run_id}/log", response_model=list[ActionLogResponse])
async def get_run_log(
    run_id: uuid.UUID,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    run = await db.get(DungeonRun, run_id)
    if not run or run.user_id != user.id:
        raise DomainException(ErrorCode.RUN_NOT_FOUND)

    result = await db.execute(
        select(ActionLog)
        .where(ActionLog.run_id == run_id)
        .order_by(ActionLog.created_at)
        .offset(offset)
        .limit(limit)
    )
    return result.scalars().all()
