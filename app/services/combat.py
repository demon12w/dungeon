"""Combat service: the transactional action engine.

Every action follows the pattern from spec §6.1:
1. SELECT ... FOR UPDATE on dungeon_runs (locks the run row)
2. Validate run state == IN_PROGRESS
3. Load + validate current PENDING turn
4. Validate the action
5. Apply mutations
6. Insert action_log
7. Mark turn RESOLVED
8. Insert next PENDING turn (or end run)
9. Commit (or rollback on any error)
"""

import json
import random
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, func as sa_func
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import (
    CRIT_CHANCE,
    CRIT_MULTIPLIER,
    DEFENDING_MODIFIER,
    FLEE_BASE_CHANCE,
    basic_attack_damage,
    heal_amount,
    xp_to_next_level,
)
from app.errors import DomainException, ErrorCode
from app.models.character import Character, CharacterSkill, Inventory, InventoryItem
from app.models.game import Item, Room, Skill, LootTable, LootTableEntry
from app.models.run import (
    ActionLog,
    AppliedStatusEffect,
    DungeonRun,
    LeaderboardEntry,
    MonsterInstance,
    RunLoot,
    RunRoom,
    Turn,
)


async def _lock_run(db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID) -> DungeonRun:
    """Step 1+2: Lock the run row and validate state."""
    result = await db.execute(
        select(DungeonRun)
        .where(DungeonRun.id == run_id, DungeonRun.user_id == user_id)
        .with_for_update()
    )
    run = result.scalar_one_or_none()
    if not run:
        raise DomainException(ErrorCode.RUN_NOT_FOUND)
    if run.state != "IN_PROGRESS":
        raise DomainException(ErrorCode.RUN_NOT_ACTIVE, f"Run state is {run.state}")
    return run


async def _get_pending_turn(db: AsyncSession, run: DungeonRun, turn_number: int) -> Turn:
    """Step 3: Load pending turn, validate actor and turn number."""
    result = await db.execute(
        select(Turn).where(
            Turn.run_id == run.id,
            Turn.state == "PENDING",
        )
    )
    turn = result.scalar_one_or_none()
    if not turn:
        raise DomainException(ErrorCode.NOT_YOUR_TURN, "No pending turn")
    if turn.actor_type != "PLAYER":
        raise DomainException(ErrorCode.NOT_YOUR_TURN, "It's a monster's turn")
    if turn.actor_id != run.character_id:
        raise DomainException(ErrorCode.NOT_YOUR_TURN, "Turn belongs to different character")
    if turn.turn_number != turn_number:
        raise DomainException(ErrorCode.TURN_OUT_OF_SYNC, f"Expected turn {turn.turn_number}, got {turn_number}")
    return turn


async def _get_alive_monsters(db: AsyncSession, run: DungeonRun) -> list[MonsterInstance]:
    """Get alive monsters in current room."""
    result = await db.execute(
        select(RunRoom).where(
            RunRoom.run_id == run.id,
            RunRoom.order_index == run.current_room_index,
        )
    )
    current_room = result.scalar_one_or_none()
    if not current_room:
        return []

    result = await db.execute(
        select(MonsterInstance).where(
            MonsterInstance.run_id == run.id,
            MonsterInstance.run_room_id == current_room.id,
            MonsterInstance.is_alive == True,
        ).order_by(MonsterInstance.id)
    )
    return list(result.scalars().all())


async def _resolve_turn(db: AsyncSession, turn: Turn):
    """Step 7: Mark turn resolved."""
    turn.state = "RESOLVED"
    turn.resolved_at = datetime.now(timezone.utc)


async def _tick_status_effects(db: AsyncSession, run: DungeonRun, character: Character):
    """Process status effect ticks on the character at turn start."""
    result = await db.execute(
        select(AppliedStatusEffect).where(
            AppliedStatusEffect.run_id == run.id,
            AppliedStatusEffect.target_type == "character",
            AppliedStatusEffect.target_id == character.id,
        )
    )
    effects = list(result.scalars().all())
    for eff in effects:
        eff.turns_remaining -= 1
        if eff.turns_remaining <= 0:
            await db.delete(eff)


async def _advance_turn(
    db: AsyncSession,
    run: DungeonRun,
    current_turn: Turn,
    character: Character,
):
    """Step 8: Insert next PENDING turn or end the run.

    Turn order: PLAYER -> each alive monster in order -> PLAYER -> ...
    If room cleared and not last room, stay on player turn (they'll use 'move').
    If character died, set run FAILED.
    If last room cleared, set run COMPLETED.
    """
    if character.hp <= 0:
        run.state = "FAILED"
        run.ended_at = datetime.now(timezone.utc)
        return

    alive_monsters = await _get_alive_monsters(db, run)
    next_turn_number = current_turn.turn_number + 1

    if not alive_monsters:
        # Room cleared — check if last room
        result = await db.execute(
            select(RunRoom).where(RunRoom.run_id == run.id).order_by(RunRoom.order_index.desc())
        )
        last_room = result.scalars().first()

        # Mark current room cleared
        result = await db.execute(
            select(RunRoom).where(
                RunRoom.run_id == run.id,
                RunRoom.order_index == run.current_room_index,
            )
        )
        current_room = result.scalar_one_or_none()
        if current_room:
            current_room.is_cleared = True

        if last_room and run.current_room_index >= last_room.order_index:
            # Dungeon complete
            run.state = "COMPLETED"
            run.ended_at = datetime.now(timezone.utc)
            # Insert leaderboard entry
            duration = int((run.ended_at - run.started_at).total_seconds())
            score = character.xp + character.gold + character.level * 100
            db.add(LeaderboardEntry(
                character_id=character.id,
                dungeon_id=run.dungeon_id,
                run_id=run.id,
                score=score,
                duration_seconds=duration,
            ))
            return

        # Room cleared but more rooms — player gets another turn to 'move'
        db.add(Turn(
            run_id=run.id,
            turn_number=next_turn_number,
            actor_type="PLAYER",
            actor_id=character.id,
        ))
        return

    # Monsters still alive — give each monster a turn, then back to player
    for monster in alive_monsters:
        db.add(Turn(
            run_id=run.id,
            turn_number=next_turn_number,
            actor_type="MONSTER",
            actor_id=monster.id,
        ))
        next_turn_number += 1

    db.add(Turn(
        run_id=run.id,
        turn_number=next_turn_number,
        actor_type="PLAYER",
        actor_id=character.id,
    ))


async def _process_monster_turns(db: AsyncSession, run: DungeonRun, character: Character):
    """Auto-resolve all consecutive monster turns after a player action.

    Each monster attacks the player. This keeps the API synchronous —
    client doesn't need to poll for monster actions.
    """
    while True:
        result = await db.execute(
            select(Turn).where(Turn.run_id == run.id, Turn.state == "PENDING")
        )
        turn = result.scalar_one_or_none()
        if not turn or turn.actor_type != "MONSTER":
            break

        # Get monster
        monster = await db.get(MonsterInstance, turn.actor_id)
        if not monster or not monster.is_alive:
            # Skip dead monster's turn
            await _resolve_turn(db, turn)
            continue

        # Check if monster is stunned
        result = await db.execute(
            select(AppliedStatusEffect).where(
                AppliedStatusEffect.run_id == run.id,
                AppliedStatusEffect.target_type == "monster_instance",
                AppliedStatusEffect.target_id == monster.id,
            )
        )
        monster_effects = list(result.scalars().all())
        stunned = False
        for eff in monster_effects:
            eff.turns_remaining -= 1
            if eff.turns_remaining <= 0:
                await db.delete(eff)
            # Check if it was a stun before decrement made it expire
            if eff.turns_remaining >= 0:
                sttype = await db.get(type(eff).effect_type.property.entity.class_, eff.effect_type_id)

        # Monster attacks player
        # Check defending status on character
        defending = False
        result = await db.execute(
            select(AppliedStatusEffect).where(
                AppliedStatusEffect.run_id == run.id,
                AppliedStatusEffect.target_type == "character",
                AppliedStatusEffect.target_id == character.id,
            )
        )
        char_effects = result.scalars().all()
        for ce in char_effects:
            from app.models.game import StatusEffectType
            se_type = await db.get(StatusEffectType, ce.effect_type_id)
            if se_type and se_type.name == "defending":
                defending = True

        damage = basic_attack_damage(monster.current_atk, character.defn)
        if defending:
            damage = max(1, int(damage * DEFENDING_MODIFIER))

        character.hp = max(0, character.hp - damage)

        # Log monster action
        db.add(ActionLog(
            turn_id=turn.id,
            run_id=run.id,
            action_type="MONSTER_ATTACK",
            payload_json={"monster_id": str(monster.id), "target": "player"},
            result_json={"damage": damage, "player_hp": character.hp},
        ))

        await _resolve_turn(db, turn)

        if character.hp <= 0:
            run.state = "FAILED"
            run.ended_at = datetime.now(timezone.utc)
            return

    # Clear defending status after monster turns
    from app.models.game import StatusEffectType
    result = await db.execute(
        select(AppliedStatusEffect)
        .join(StatusEffectType)
        .where(
            AppliedStatusEffect.run_id == run.id,
            AppliedStatusEffect.target_type == "character",
            AppliedStatusEffect.target_id == character.id,
            StatusEffectType.name == "defending",
        )
    )
    for eff in result.scalars().all():
        await db.delete(eff)


async def _grant_xp(db: AsyncSession, character: Character, xp: int):
    """Add XP and handle level-ups."""
    character.xp += xp
    while character.xp >= xp_to_next_level(character.level):
        character.xp -= xp_to_next_level(character.level)
        character.level += 1
        # Stat gains on level up
        character.max_hp += 10
        character.hp = character.max_hp
        character.max_mp += 5
        character.mp = character.max_mp
        character.atk += 2
        character.defn += 1


async def _generate_loot(db: AsyncSession, run: DungeonRun, monster: MonsterInstance, run_room_id: uuid.UUID):
    """Roll loot from monster's loot table, add to run_loot."""
    if not monster.monster_template_id:
        return
    from app.models.game import Monster as MonsterTemplate
    template = await db.get(MonsterTemplate, monster.monster_template_id)
    if not template or not template.loot_table_id:
        return

    result = await db.execute(
        select(LootTableEntry).where(LootTableEntry.loot_table_id == template.loot_table_id)
    )
    entries = result.scalars().all()
    for entry in entries:
        if random.random() <= entry.drop_chance:
            qty = random.randint(entry.min_qty, entry.max_qty)
            db.add(RunLoot(
                run_id=run.id,
                run_room_id=run_room_id,
                item_id=entry.item_id,
                quantity=qty,
            ))


async def execute_attack(
    db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID,
    turn_number: int, target_id: uuid.UUID,
) -> tuple[ActionLog, DungeonRun]:
    """Full transactional attack action."""
    run = await _lock_run(db, run_id, user_id)
    turn = await _get_pending_turn(db, run, turn_number)
    character = await db.get(Character, run.character_id)

    # Validate target
    monster = await db.get(MonsterInstance, target_id)
    if not monster or monster.run_id != run.id:
        raise DomainException(ErrorCode.TARGET_INVALID)
    if not monster.is_alive:
        raise DomainException(ErrorCode.TARGET_DEAD)

    # Calculate damage
    damage = basic_attack_damage(character.atk, monster.current_def)
    is_crit = random.random() < CRIT_CHANCE
    if is_crit:
        damage = int(damage * CRIT_MULTIPLIER)

    # Apply damage
    monster.current_hp = max(0, monster.current_hp - damage)
    killed = monster.current_hp <= 0
    if killed:
        monster.is_alive = False

    result_data = {
        "damage": damage,
        "is_crit": is_crit,
        "target_hp": monster.current_hp,
        "killed": killed,
    }

    if killed:
        await _grant_xp(db, character, monster.xp_reward)
        result_data["xp_gained"] = monster.xp_reward
        # Get current room for loot
        room_result = await db.execute(
            select(RunRoom).where(
                RunRoom.run_id == run.id,
                RunRoom.order_index == run.current_room_index,
            )
        )
        current_room = room_result.scalar_one_or_none()
        if current_room:
            await _generate_loot(db, run, monster, current_room.id)

    # Log
    log = ActionLog(
        turn_id=turn.id,
        run_id=run.id,
        action_type="ATTACK",
        payload_json={"target_id": str(target_id)},
        result_json=result_data,
    )
    db.add(log)

    await _resolve_turn(db, turn)
    await _advance_turn(db, run, turn, character)
    await db.flush()
    await _process_monster_turns(db, run, character)

    return log, run


async def execute_skill(
    db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID,
    turn_number: int, skill_id: uuid.UUID, target_id: uuid.UUID, target_type: str,
) -> tuple[ActionLog, DungeonRun]:
    """Use a skill."""
    run = await _lock_run(db, run_id, user_id)
    turn = await _get_pending_turn(db, run, turn_number)
    character = await db.get(Character, run.character_id)

    # Validate skill ownership + cooldown
    result = await db.execute(
        select(CharacterSkill).where(
            CharacterSkill.character_id == character.id,
            CharacterSkill.skill_id == skill_id,
        )
    )
    char_skill = result.scalar_one_or_none()
    if not char_skill:
        raise DomainException(ErrorCode.TARGET_INVALID, "Character doesn't know this skill")

    skill = await db.get(Skill, skill_id)
    if char_skill.cooldown_remaining > 0:
        raise DomainException(ErrorCode.SKILL_ON_COOLDOWN, f"Cooldown: {char_skill.cooldown_remaining} turns remaining")
    if character.mp < skill.mp_cost:
        raise DomainException(ErrorCode.INSUFFICIENT_MP, f"Need {skill.mp_cost} MP, have {character.mp}")

    # Deduct MP and set cooldown
    character.mp -= skill.mp_cost
    char_skill.cooldown_remaining = skill.cooldown

    effect = skill.effect_json
    result_data = {"skill": skill.name, "mp_cost": skill.mp_cost}

    if effect.get("type") == "damage":
        # Damage skill — target must be a monster
        monster = await db.get(MonsterInstance, target_id)
        if not monster or monster.run_id != run.id:
            raise DomainException(ErrorCode.TARGET_INVALID)
        if not monster.is_alive:
            raise DomainException(ErrorCode.TARGET_DEAD)

        base = effect.get("base", 0)
        damage = base
        if effect.get("scaling") == "atk":
            damage += character.atk // 2

        crit_bonus = effect.get("crit_bonus", 0)
        is_crit = random.random() < (CRIT_CHANCE + crit_bonus)
        if is_crit:
            damage = int(damage * CRIT_MULTIPLIER)

        monster.current_hp = max(0, monster.current_hp - damage)
        killed = monster.current_hp <= 0
        if killed:
            monster.is_alive = False

        result_data.update({"damage": damage, "is_crit": is_crit, "target_hp": monster.current_hp, "killed": killed})

        if killed:
            await _grant_xp(db, character, monster.xp_reward)
            result_data["xp_gained"] = monster.xp_reward
            room_result = await db.execute(
                select(RunRoom).where(RunRoom.run_id == run.id, RunRoom.order_index == run.current_room_index)
            )
            current_room = room_result.scalar_one_or_none()
            if current_room:
                await _generate_loot(db, run, monster, current_room.id)

        # Apply status effect if skill has one
        if "status" in effect:
            from app.models.game import StatusEffectType
            se_result = await db.execute(
                select(StatusEffectType).where(StatusEffectType.name == effect["status"])
            )
            se_type = se_result.scalar_one_or_none()
            if se_type and monster.is_alive:
                db.add(AppliedStatusEffect(
                    run_id=run.id,
                    target_type="monster_instance",
                    target_id=monster.id,
                    effect_type_id=se_type.id,
                    turns_remaining=effect.get("duration", 2),
                    source_id=character.id,
                ))
                result_data["status_applied"] = effect["status"]

    elif effect.get("type") == "heal":
        base = effect.get("base", 0)
        amount = heal_amount(base, character.level)
        character.hp = min(character.max_hp, character.hp + amount)
        result_data.update({"heal": amount, "hp": character.hp})

    log = ActionLog(
        turn_id=turn.id,
        run_id=run.id,
        action_type="SKILL",
        payload_json={"skill_id": str(skill_id), "target_id": str(target_id), "target_type": target_type},
        result_json=result_data,
    )
    db.add(log)

    await _resolve_turn(db, turn)
    await _advance_turn(db, run, turn, character)
    await db.flush()
    await _process_monster_turns(db, run, character)

    return log, run


async def execute_item(
    db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID,
    turn_number: int, inventory_item_id: uuid.UUID, target_id: uuid.UUID | None,
) -> tuple[ActionLog, DungeonRun]:
    """Use a consumable item."""
    run = await _lock_run(db, run_id, user_id)
    turn = await _get_pending_turn(db, run, turn_number)
    character = await db.get(Character, run.character_id)

    # Get inventory item
    inv_item = await db.get(InventoryItem, inventory_item_id)
    if not inv_item:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    # Verify it belongs to character
    inventory = await db.get(Inventory, inv_item.inventory_id)
    if not inventory or inventory.character_id != character.id:
        raise DomainException(ErrorCode.ITEM_NOT_FOUND)

    item = await db.get(Item, inv_item.item_id)
    if item.item_type != "consumable":
        raise DomainException(ErrorCode.TARGET_INVALID, "Can only use consumable items in combat")

    mods = item.stat_modifiers or {}
    result_data = {"item": item.name}

    if "heal" in mods:
        character.hp = min(character.max_hp, character.hp + mods["heal"])
        result_data["heal"] = mods["heal"]
        result_data["hp"] = character.hp
    if "mp_restore" in mods:
        character.mp = min(character.max_mp, character.mp + mods["mp_restore"])
        result_data["mp_restore"] = mods["mp_restore"]
        result_data["mp"] = character.mp

    # Consume item
    inv_item.quantity -= 1
    if inv_item.quantity <= 0:
        await db.delete(inv_item)

    log = ActionLog(
        turn_id=turn.id,
        run_id=run.id,
        action_type="ITEM",
        payload_json={"inventory_item_id": str(inventory_item_id)},
        result_json=result_data,
    )
    db.add(log)

    await _resolve_turn(db, turn)
    await _advance_turn(db, run, turn, character)
    await db.flush()
    await _process_monster_turns(db, run, character)

    return log, run


async def execute_defend(
    db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID,
    turn_number: int,
) -> tuple[ActionLog, DungeonRun]:
    """Defend — halves incoming damage until next player turn."""
    run = await _lock_run(db, run_id, user_id)
    turn = await _get_pending_turn(db, run, turn_number)
    character = await db.get(Character, run.character_id)

    # Apply defending status effect
    from app.models.game import StatusEffectType
    result = await db.execute(
        select(StatusEffectType).where(StatusEffectType.name == "defending")
    )
    defending_type = result.scalar_one_or_none()
    if defending_type:
        db.add(AppliedStatusEffect(
            run_id=run.id,
            target_type="character",
            target_id=character.id,
            effect_type_id=defending_type.id,
            turns_remaining=99,  # cleared after monster turns
            source_id=character.id,
        ))

    log = ActionLog(
        turn_id=turn.id,
        run_id=run.id,
        action_type="DEFEND",
        payload_json={},
        result_json={"message": "Defending — incoming damage halved"},
    )
    db.add(log)

    await _resolve_turn(db, turn)
    await _advance_turn(db, run, turn, character)
    await db.flush()
    await _process_monster_turns(db, run, character)

    return log, run


async def execute_move(
    db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID,
    turn_number: int,
) -> tuple[ActionLog, DungeonRun]:
    """Move to next room. Only legal if current room is cleared."""
    run = await _lock_run(db, run_id, user_id)
    turn = await _get_pending_turn(db, run, turn_number)
    character = await db.get(Character, run.character_id)

    # Check room cleared
    alive = await _get_alive_monsters(db, run)
    if alive:
        raise DomainException(ErrorCode.ROOM_NOT_CLEARED, "Monsters still alive in current room")

    run.current_room_index += 1

    # Spawn monsters for new room
    result = await db.execute(
        select(RunRoom).where(
            RunRoom.run_id == run.id,
            RunRoom.order_index == run.current_room_index,
        )
    )
    new_room = result.scalar_one_or_none()

    result_data = {"new_room_index": run.current_room_index}

    if new_room:
        # Load room template for monster data
        room_template = await db.get(Room, new_room.room_template_id)
        if room_template and room_template.monster_ids_json:
            monster_ids = json.loads(room_template.monster_ids_json)
            from app.models.game import Monster as MonsterTemplate
            for mid_str in monster_ids:
                mid = uuid.UUID(mid_str)
                template = await db.get(MonsterTemplate, mid)
                if template:
                    db.add(MonsterInstance(
                        run_id=run.id,
                        run_room_id=new_room.id,
                        monster_template_id=template.id,
                        name=template.name,
                        current_hp=template.base_hp,
                        max_hp=template.base_hp,
                        current_atk=template.base_atk,
                        current_def=template.base_def,
                        xp_reward=template.xp_reward,
                    ))
        await db.flush()

        # Check if room has monsters — if so, start combat turns
        new_alive = await _get_alive_monsters(db, run)
        result_data["room_type"] = new_room.room_type
        result_data["monsters_count"] = len(new_alive)

        if new_room.room_type == "rest":
            # Rest room: heal character
            heal = character.max_hp // 4
            character.hp = min(character.max_hp, character.hp + heal)
            character.mp = min(character.max_mp, character.mp + character.max_mp // 4)
            result_data["healed_hp"] = heal
            new_room.is_cleared = True

        if new_room.room_type == "treasure":
            # Auto-generate some loot
            new_room.is_cleared = True

    log = ActionLog(
        turn_id=turn.id,
        run_id=run.id,
        action_type="MOVE",
        payload_json={},
        result_json=result_data,
    )
    db.add(log)

    await _resolve_turn(db, turn)

    # Create next player turn
    next_num = turn.turn_number + 1
    db.add(Turn(
        run_id=run.id,
        turn_number=next_num,
        actor_type="PLAYER",
        actor_id=character.id,
    ))

    # Reduce all skill cooldowns by 1 between rooms
    result = await db.execute(
        select(CharacterSkill).where(
            CharacterSkill.character_id == character.id,
            CharacterSkill.cooldown_remaining > 0,
        )
    )
    for cs in result.scalars().all():
        cs.cooldown_remaining = max(0, cs.cooldown_remaining - 1)

    return log, run


async def execute_flee(
    db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID,
    turn_number: int,
) -> tuple[ActionLog, DungeonRun]:
    """Attempt to flee. Chance-based. On success: run FAILED but keep inventory."""
    run = await _lock_run(db, run_id, user_id)
    turn = await _get_pending_turn(db, run, turn_number)
    character = await db.get(Character, run.character_id)

    success = random.random() < FLEE_BASE_CHANCE

    result_data = {"fled": success}

    if success:
        run.state = "FAILED"
        run.ended_at = datetime.now(timezone.utc)
        result_data["message"] = "Escaped the dungeon"
    else:
        result_data["message"] = "Failed to escape"

    log = ActionLog(
        turn_id=turn.id,
        run_id=run.id,
        action_type="FLEE",
        payload_json={},
        result_json=result_data,
    )
    db.add(log)

    await _resolve_turn(db, turn)

    if not success:
        await _advance_turn(db, run, turn, character)
        await db.flush()
        await _process_monster_turns(db, run, character)

    return log, run
