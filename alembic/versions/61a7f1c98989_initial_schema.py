"""initial_schema

Revision ID: 61a7f1c98989
Revises:
Create Date: 2026-04-13 05:59:29.140511

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '61a7f1c98989'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── Auth & identity ──

    op.create_table('users',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('email', sa.String(255), nullable=False, unique=True, index=True),
        sa.Column('password_hash', sa.Text, nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='ACTIVE'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('ACTIVE', 'BANNED', 'DELETED')", name='ck_users_status'),
    )

    op.create_table('sessions',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('ip', sa.String(45), nullable=True),
        sa.Column('user_agent', sa.Text, nullable=True),
        sa.Column('is_active', sa.Boolean, server_default='true'),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table('refresh_tokens',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('session_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('sessions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('family_id', postgresql.UUID(as_uuid=True), nullable=False, index=True),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('parent_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('refresh_tokens.id'), nullable=True),
        sa.Column('is_used', sa.Boolean, server_default='false'),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('ip', sa.String(45), nullable=True),
        sa.Column('user_agent', sa.Text, nullable=True),
    )

    op.create_table('idempotency_keys',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('key', sa.String(255), nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False),
        sa.Column('response_json', sa.Text, nullable=False),
        sa.Column('status_code', sa.Integer, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint('user_id', 'key', name='uq_idempotency_user_key'),
    )

    op.create_table('rate_limit_buckets',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('bucket_name', sa.String(100), nullable=False),
        sa.Column('token_count', sa.Integer, server_default='0'),
        sa.Column('window_start', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint('user_id', 'bucket_name', name='uq_rate_limit_user_bucket'),
    )

    # ── Game definition (static) ──

    op.create_table('character_classes',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(50), nullable=False, unique=True),
        sa.Column('description', sa.Text, nullable=False, server_default=''),
        sa.Column('base_hp', sa.Integer, nullable=False),
        sa.Column('base_mp', sa.Integer, nullable=False),
        sa.Column('base_atk', sa.Integer, nullable=False),
        sa.Column('base_def', sa.Integer, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table('items',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
        sa.Column('item_type', sa.String(20), nullable=False),
        sa.Column('slot', sa.String(20), nullable=True),
        sa.Column('stat_modifiers', postgresql.JSONB, nullable=True),
        sa.Column('stack_size', sa.Integer, nullable=False, server_default='1'),
        sa.Column('buy_price', sa.Integer, nullable=False, server_default='0'),
        sa.Column('sell_price', sa.Integer, nullable=False, server_default='0'),
        sa.Column('description', sa.Text, nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("item_type IN ('weapon', 'armor', 'consumable')", name='ck_items_type'),
    )

    op.create_table('loot_tables',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
    )

    op.create_table('loot_table_entries',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('loot_table_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('loot_tables.id', ondelete='CASCADE'), nullable=False),
        sa.Column('item_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('drop_chance', sa.Float, nullable=False, server_default='0.5'),
        sa.Column('min_qty', sa.Integer, nullable=False, server_default='1'),
        sa.Column('max_qty', sa.Integer, nullable=False, server_default='1'),
        sa.CheckConstraint('drop_chance >= 0 AND drop_chance <= 1', name='ck_loot_drop_chance'),
        sa.CheckConstraint('min_qty > 0 AND max_qty >= min_qty', name='ck_loot_qty'),
    )

    op.create_table('monsters',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
        sa.Column('base_hp', sa.Integer, nullable=False),
        sa.Column('base_atk', sa.Integer, nullable=False),
        sa.Column('base_def', sa.Integer, nullable=False),
        sa.Column('xp_reward', sa.Integer, nullable=False, server_default='10'),
        sa.Column('loot_table_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('loot_tables.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint('base_hp > 0', name='ck_monsters_hp'),
    )

    op.create_table('dungeons',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
        sa.Column('difficulty', sa.String(20), nullable=False, server_default='NORMAL'),
        sa.Column('room_count', sa.Integer, nullable=False),
        sa.Column('recommended_level', sa.Integer, nullable=False, server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("difficulty IN ('EASY', 'NORMAL', 'HARD')", name='ck_dungeons_difficulty'),
        sa.CheckConstraint('room_count > 0', name='ck_dungeons_room_count'),
    )

    op.create_table('rooms',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('dungeon_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeons.id', ondelete='CASCADE'), nullable=False),
        sa.Column('order_index', sa.Integer, nullable=False),
        sa.Column('room_type', sa.String(20), nullable=False),
        sa.Column('monster_ids_json', sa.Text, nullable=True),
        sa.CheckConstraint("room_type IN ('combat', 'treasure', 'rest', 'boss')", name='ck_rooms_type'),
    )

    op.create_table('skills',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(100), nullable=False, unique=True),
        sa.Column('class_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('character_classes.id'), nullable=True),
        sa.Column('mp_cost', sa.Integer, nullable=False, server_default='0'),
        sa.Column('cooldown', sa.Integer, nullable=False, server_default='0'),
        sa.Column('effect_json', postgresql.JSONB, nullable=False),
        sa.Column('description', sa.Text, nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint('mp_cost >= 0', name='ck_skills_mp_cost'),
        sa.CheckConstraint('cooldown >= 0', name='ck_skills_cooldown'),
    )

    op.create_table('status_effect_types',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(50), nullable=False, unique=True),
        sa.Column('tick_effect_json', postgresql.JSONB, nullable=False),
        sa.Column('description', sa.Text, nullable=False, server_default=''),
    )

    # ── Per-user game state ──

    op.create_table('characters',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('class_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('character_classes.id'), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('level', sa.Integer, nullable=False, server_default='1'),
        sa.Column('xp', sa.Integer, nullable=False, server_default='0'),
        sa.Column('hp', sa.Integer, nullable=False),
        sa.Column('max_hp', sa.Integer, nullable=False),
        sa.Column('mp', sa.Integer, nullable=False),
        sa.Column('max_mp', sa.Integer, nullable=False),
        sa.Column('atk', sa.Integer, nullable=False),
        sa.Column('defn', sa.Integer, nullable=False),
        sa.Column('gold', sa.Integer, nullable=False, server_default='0'),
        sa.Column('status', sa.String(20), nullable=False, server_default='ACTIVE'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint('user_id', 'name', name='uq_character_user_name'),
        sa.CheckConstraint("status IN ('ACTIVE', 'DELETED')", name='ck_characters_status'),
        sa.CheckConstraint('level >= 1', name='ck_characters_level'),
        sa.CheckConstraint('hp >= 0', name='ck_characters_hp'),
        sa.CheckConstraint('gold >= 0', name='ck_characters_gold'),
    )

    op.create_table('character_skills',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('character_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('characters.id', ondelete='CASCADE'), nullable=False),
        sa.Column('skill_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('skills.id'), nullable=False),
        sa.Column('cooldown_remaining', sa.Integer, nullable=False, server_default='0'),
        sa.UniqueConstraint('character_id', 'skill_id', name='uq_character_skill'),
    )

    op.create_table('inventories',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('character_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('characters.id', ondelete='CASCADE'), nullable=False, unique=True),
    )

    op.create_table('inventory_items',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('inventory_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('inventories.id', ondelete='CASCADE'), nullable=False),
        sa.Column('item_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False, server_default='1'),
        sa.Column('equipped_slot', sa.String(20), nullable=True),
        sa.CheckConstraint('quantity > 0', name='ck_inv_items_qty'),
    )

    # ── Run state ──

    op.create_table('dungeon_runs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('character_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('characters.id'), nullable=False),
        sa.Column('dungeon_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeons.id'), nullable=False),
        sa.Column('state', sa.String(20), nullable=False, server_default='WAITING'),
        sa.Column('current_room_index', sa.Integer, nullable=False, server_default='0'),
        sa.Column('seed', sa.Integer, nullable=False, server_default='0'),
        sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('WAITING', 'IN_PROGRESS', 'COMPLETED', 'FAILED')", name='ck_runs_state'),
    )

    op.create_table('run_rooms',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeon_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('room_template_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('rooms.id'), nullable=False),
        sa.Column('order_index', sa.Integer, nullable=False),
        sa.Column('room_type', sa.String(20), nullable=False),
        sa.Column('is_cleared', sa.Boolean, server_default='false'),
    )

    op.create_table('monster_instances',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeon_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('run_room_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('run_rooms.id', ondelete='CASCADE'), nullable=False),
        sa.Column('monster_template_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('monsters.id'), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('current_hp', sa.Integer, nullable=False),
        sa.Column('max_hp', sa.Integer, nullable=False),
        sa.Column('current_atk', sa.Integer, nullable=False),
        sa.Column('current_def', sa.Integer, nullable=False),
        sa.Column('xp_reward', sa.Integer, nullable=False),
        sa.Column('is_alive', sa.Boolean, server_default='true'),
        sa.CheckConstraint('current_hp >= 0', name='ck_monster_inst_hp'),
    )

    # Partial index: fast lookup of alive monsters in a room
    op.create_index('ix_monster_instances_alive', 'monster_instances',
        ['run_id', 'run_room_id'],
        postgresql_where=sa.text('is_alive = true'))

    op.create_table('turns',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeon_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('turn_number', sa.Integer, nullable=False),
        sa.Column('actor_type', sa.String(20), nullable=False),
        sa.Column('actor_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('state', sa.String(20), nullable=False, server_default='PENDING'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('PENDING', 'RESOLVED')", name='ck_turns_state'),
        sa.CheckConstraint("actor_type IN ('PLAYER', 'MONSTER')", name='ck_turns_actor_type'),
    )

    # Spec §3.2: never more than one PENDING turn per run
    op.create_index('one_pending_turn_per_run', 'turns',
        ['run_id'], unique=True,
        postgresql_where=sa.text("state = 'PENDING'"))

    op.create_table('action_logs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('turn_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('turns.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeon_runs.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('action_type', sa.String(30), nullable=False),
        sa.Column('payload_json', postgresql.JSONB, nullable=False, server_default='{}'),
        sa.Column('result_json', postgresql.JSONB, nullable=False, server_default='{}'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table('applied_status_effects',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeon_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('target_type', sa.String(20), nullable=False),
        sa.Column('target_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('effect_type_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('status_effect_types.id'), nullable=False),
        sa.Column('stacks', sa.Integer, nullable=False, server_default='1'),
        sa.Column('turns_remaining', sa.Integer, nullable=False),
        sa.Column('source_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.CheckConstraint("target_type IN ('character', 'monster_instance')", name='ck_status_target_type'),
    )

    op.create_table('run_loot',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeon_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('run_room_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('run_rooms.id', ondelete='CASCADE'), nullable=False),
        sa.Column('item_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False, server_default='1'),
        sa.Column('is_claimed', sa.Boolean, server_default='false'),
        sa.CheckConstraint('quantity > 0', name='ck_run_loot_qty'),
    )

    # ── Meta / progression ──

    op.create_table('leaderboard_entries',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('character_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('characters.id'), nullable=False),
        sa.Column('dungeon_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeons.id'), nullable=False),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('dungeon_runs.id'), nullable=False, unique=True),
        sa.Column('score', sa.Integer, nullable=False),
        sa.Column('duration_seconds', sa.Integer, nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_leaderboard_dungeon_score', 'leaderboard_entries', ['dungeon_id', 'score'])

    op.create_table('shop_listings',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('item_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('price', sa.Integer, nullable=False),
        sa.Column('stock', sa.Integer, nullable=False, server_default='-1'),
        sa.CheckConstraint('price > 0', name='ck_shop_price'),
    )

    op.create_table('purchase_logs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('character_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('characters.id'), nullable=False),
        sa.Column('item_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('total_price', sa.Integer, nullable=False),
        sa.Column('action', sa.String(10), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("action IN ('BUY', 'SELL')", name='ck_purchase_action'),
    )

    # ── Append-only triggers (spec §6.4) ──

    op.execute("""
        CREATE OR REPLACE FUNCTION reject_modify() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'append-only table'; END;
        $$ LANGUAGE plpgsql;
    """)

    op.execute("""
        CREATE TRIGGER action_logs_no_update
        BEFORE UPDATE OR DELETE ON action_logs
        FOR EACH ROW EXECUTE FUNCTION reject_modify();
    """)

    op.execute("""
        CREATE TRIGGER purchase_logs_no_update
        BEFORE UPDATE OR DELETE ON purchase_logs
        FOR EACH ROW EXECUTE FUNCTION reject_modify();
    """)

    # ── Partial unique index: one active run per character ──

    op.create_index('one_active_run_per_character', 'dungeon_runs',
        ['character_id'], unique=True,
        postgresql_where=sa.text("state IN ('WAITING', 'IN_PROGRESS')"))


def downgrade() -> None:
    # Triggers
    op.execute("DROP TRIGGER IF EXISTS purchase_logs_no_update ON purchase_logs;")
    op.execute("DROP TRIGGER IF EXISTS action_logs_no_update ON action_logs;")
    op.execute("DROP FUNCTION IF EXISTS reject_modify();")

    # Indexes
    op.drop_index('one_active_run_per_character', table_name='dungeon_runs')
    op.drop_index('ix_leaderboard_dungeon_score', table_name='leaderboard_entries')
    op.drop_index('one_pending_turn_per_run', table_name='turns')
    op.drop_index('ix_monster_instances_alive', table_name='monster_instances')

    # Tables in reverse dependency order
    for table in [
        'purchase_logs', 'shop_listings', 'leaderboard_entries',
        'run_loot', 'applied_status_effects', 'action_logs', 'turns',
        'monster_instances', 'run_rooms', 'dungeon_runs',
        'inventory_items', 'inventories', 'character_skills', 'characters',
        'status_effect_types', 'skills', 'rooms', 'dungeons', 'monsters',
        'loot_table_entries', 'loot_tables', 'items', 'character_classes',
        'rate_limit_buckets', 'idempotency_keys', 'refresh_tokens', 'sessions', 'users',
    ]:
        op.drop_table(table)
