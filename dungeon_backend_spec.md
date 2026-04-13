# Turn-Based Dungeon Backend — Build Spec

> Stack: **FastAPI** (async) + **PostgreSQL** + **SQLAlchemy 2.0 (async)** + **Alembic** + **Pydantic v2** + **uv** package manager.
> No Redis, no queues, no WebSockets, **no tests**. Everything that would normally live in a cache or a queue is implemented directly against Postgres so the limits of that approach become obvious by hand.
> Project is intentionally MVP-shaped but with enough surface area to expose real backend problems: locking, idempotency, transactional integrity, token rotation, state machines, derived state.

---

## 0. Goals of this project (read first)

This is a learning project. The point is **not** to ship a game. The point is to:

1. Force every game action through a single DB transaction so the cost of correctness is visible.
2. Implement turn enforcement and state machines without relying on in-memory state — the database is the only source of truth.
3. Use `SELECT ... FOR UPDATE` row-level locking (PostgreSQL docs: [Explicit Locking § 13.3.2](https://www.postgresql.org/docs/current/explicit-locking.html#LOCKING-ROWS)) to handle concurrent action requests for the same run.
4. Implement JWT auth with refresh rotation + reuse detection without a session store, then notice where it hurts.
5. Use Postgres for things you would *normally* offload — rate limiting, idempotency keys, leaderboard ranking, scheduled cleanup of stale runs — so when you later reach for Redis/queues you understand exactly which problem they solve.

A note appears in each section labeled **"Why no Redis here"** explaining what would normally be cached/queued and what the Postgres-only cost is. Do not skip those.

---

## 1. Tech + project layout

```
dungeon/
  pyproject.toml          # uv-managed
  alembic.ini
  alembic/
  app/
    main.py               # FastAPI app factory, middleware, router include
    config.py             # pydantic-settings, env vars
    database.py           # async engine, async_session_maker, get_db
    deps.py               # auth deps, current_user, current_character
    security.py           # password hashing, JWT encode/decode
    models/               # SQLAlchemy 2.0 declarative models
    schemas/              # Pydantic v2 request/response models
    routes/               # APIRouter modules
    services/             # business logic (action resolution, turn engine)
    errors.py             # DomainException + ErrorCode enum
    constants.py          # game tuning numbers
```

References:
- FastAPI project structure: [Bigger Applications](https://fastapi.tiangolo.com/tutorial/bigger-applications/)
- SQLAlchemy 2.0 async ORM: [docs](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)
- Pydantic v2 settings: [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- uv: [docs.astral.sh/uv](https://docs.astral.sh/uv/)

---

## 2. Entities (tables)

The original spec had 7 entities. The expanded set below adds the things you actually need to make turn-based combat feel like a game and to expose more backend problems.

### 2.1 Auth & identity

| Table | Purpose |
|---|---|
| `users` | account row, email + password hash, status |
| `refresh_tokens` | rotated refresh tokens with family tracking for reuse detection |
| `sessions` | one row per active login (device, ip, ua, last_seen) |
| `idempotency_keys` | (user_id, key) -> response hash, for safe action retries |
| `rate_limit_buckets` | (user_id, bucket_name) -> token count + window_start |

### 2.2 Game definition (static / template data — seeded, not user-generated)

| Table | Purpose |
|---|---|
| `character_classes` | warrior / mage / rogue, base stats, starting skills |
| `dungeons` | dungeon template: name, difficulty, room_count, recommended_level |
| `rooms` | template room belonging to a dungeon: order_index, room_type (combat/treasure/rest/boss) |
| `monsters` | monster template: name, base_hp, base_atk, base_def, xp_reward, loot_table_id |
| `loot_tables` | named drop table |
| `loot_table_entries` | loot_table_id -> item_id, drop_chance, min_qty, max_qty |
| `items` | item template: name, slot, type (weapon/armor/consumable), stat modifiers, stack_size |
| `skills` | skill template: name, class restriction, mp_cost, cooldown, effect_json |
| `status_effect_types` | poison / stun / regen / atk_buff / def_buff, tick behavior |

> **Why "template" vs "instance" tables?** Static templates are immutable game data. Instance tables (next section) are the per-run mutable state. Mixing them is the most common mistake in junior game backends — once mixed you cannot rebalance the game without corrupting saves. See "instance vs definition" in Eric Evans' *Domain-Driven Design*, ch. 5 (entities vs value objects), and the way Path of Exile splits "BaseType" from "Item" instances.

### 2.3 Per-user game state

| Table | Purpose |
|---|---|
| `characters` | a character belongs to a user; class_id, name, level, xp, hp, max_hp, mp, max_mp, atk, def, gold, status |
| `character_skills` | learned skills per character, current cooldown_remaining |
| `inventories` | one row per character (1:1) — exists so you can put inventory-wide fields here later (max_slots, weight) |
| `inventory_items` | inventory_id, item_id, quantity, equipped_slot (nullable) |

### 2.4 Run state (the actual game session)

| Table | Purpose |
|---|---|
| `dungeon_runs` | run instance: user_id, character_id, dungeon_id, state (WAITING/IN_PROGRESS/COMPLETED/FAILED), current_room_id, current_turn_id, started_at, ended_at, seed |
| `run_rooms` | snapshot of each room for this run (so changing the template later doesn't break the run) |
| `monster_instances` | run_id, room_id, monster_id, current_hp, current_atk, current_def, is_alive |
| `turns` | run_id, turn_number, actor_type (PLAYER/MONSTER), actor_id, state (PENDING/RESOLVED), created_at, resolved_at |
| `action_logs` | turn_id, action_type, payload_json, result_json, created_at — append-only, never updated |
| `applied_status_effects` | target_type (character/monster_instance), target_id, effect_type_id, stacks, turns_remaining, source_id |
| `run_loot` | per-run pending loot pickups (so loot exists in the world before being collected) |

### 2.5 Meta / progression

| Table | Purpose |
|---|---|
| `leaderboard_entries` | one per completed run: character_id, dungeon_id, score, duration_seconds, completed_at |
| `shop_listings` | between-run shop, item_id + price + stock |
| `purchase_logs` | append-only buy/sell history |

This is roughly **27 tables**. That sounds like a lot but most are tiny. The point is to see how a real schema spreads.

---

## 3. State machines

### 3.1 `dungeon_runs.state`

```
WAITING ──start──▶ IN_PROGRESS ──last_room_cleared──▶ COMPLETED
                       │
                       └──character_died / abandoned──▶ FAILED
```

Allowed transitions are enforced **in code AND in a CHECK constraint** so a buggy service cannot insert an invalid state. Postgres CHECK constraint reference: [docs](https://www.postgresql.org/docs/current/ddl-constraints.html).

### 3.2 `turns.state`

```
PENDING ──action_resolved──▶ RESOLVED
```

Each turn row is created in PENDING when it becomes that actor's turn, and flipped to RESOLVED at the end of the same transaction that writes its `action_log`. There is **never** more than one PENDING turn per run — enforce with a partial unique index:

```sql
CREATE UNIQUE INDEX one_pending_turn_per_run
  ON turns (run_id) WHERE state = 'PENDING';
```

Partial indexes: [Postgres docs § 11.8](https://www.postgresql.org/docs/current/indexes-partial.html). This is the cheapest possible "queue per run" — exactly the place where you'd later reach for Redis. Note it now.

### 3.3 Turn order (initiative)

For MVP: strict alternation. PLAYER_TURN -> MONSTER_TURN -> PLAYER_TURN. If multiple monsters are in the room they each get their own MONSTER_TURN row in order of `monster_instances.id`. After the last monster acts, a new PLAYER_TURN row is inserted.

---

## 4. Auth (hardened)

Reuses the patterns from RFC 6749 / RFC 7009 / RFC 9700 (OAuth 2.0 Security Best Current Practice — see [draft-ietf-oauth-security-topics](https://datatracker.ietf.org/doc/html/draft-ietf-oauth-security-topics)).

### 4.1 Password storage

- **Argon2id** via `argon2-cffi`. OWASP recommends Argon2id as first choice: [Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).
- Parameters: m=19 MiB, t=2, p=1 (OWASP minimum). Store full PHC string in `users.password_hash`.
- Never log password fields. `Field(exclude=True)` on Pydantic models.

### 4.2 JWT structure

- **Access token**: short-lived (15 min). HS256 signed. Claims: `sub` (user id), `sid` (session id), `iat`, `exp`, `type=access`. RFC 7519: [tools.ietf.org/html/rfc7519](https://datatracker.ietf.org/doc/html/rfc7519).
- **Refresh token**: opaque random 256-bit value, **stored hashed** (sha256) in `refresh_tokens`. Not a JWT. Reasoning: refresh tokens must be revocable; storing them hashed makes a DB leak less catastrophic. See OAuth BCP § 4.13.
- Refresh token row: `id, user_id, session_id, family_id, token_hash, parent_id, is_used, expires_at, created_at, ip, user_agent`.

### 4.3 Refresh rotation with reuse detection

When `/auth/refresh` is called:

1. Hash the presented token, look up the row `FOR UPDATE`.
2. If `is_used = true` -> **reuse detected**: invalidate the entire `family_id` and force re-login. This is the OAuth BCP § 2.2.2 "automatic reuse detection" pattern.
3. Otherwise mark old row `is_used = true`, insert new row with same `family_id`, return new access + new refresh.
4. All in one transaction.

### 4.4 Routes

| Method | Path | Notes |
|---|---|---|
| POST | `/auth/register` | email + password, returns 201 + tokens |
| POST | `/auth/login` | returns access + refresh + session_id |
| POST | `/auth/refresh` | rotates refresh, see above |
| POST | `/auth/logout` | revokes current session's refresh family. RFC 7009 silent-success: returns 200 even if token already invalid |
| POST | `/auth/logout-all` | revokes every session for user |
| GET | `/auth/me` | current user profile |
| GET | `/auth/sessions` | list active sessions (id, ip, ua, last_seen, current?) |
| DELETE | `/auth/sessions/{id}` | revoke a specific session |

### 4.5 Why no Redis here

Normally rate limits and "is this access token revoked" checks live in Redis because each request hits them. Here they live in `rate_limit_buckets` and are checked per request inside the same transaction as the action. **Cost to observe:** every authenticated request will do at least one extra `SELECT ... FOR UPDATE` on a hot row. Watch `pg_stat_statements` for `rate_limit_buckets` becoming the top query — that's the moment Redis starts paying for itself.

---

## 5. Routes (full surface)

All routes return JSON. All errors use a `DomainException` -> ErrorCode -> HTTP status mapping (RFC 9457 Problem Details: [tools.ietf.org/html/rfc9457](https://datatracker.ietf.org/doc/html/rfc9457)).

### 5.1 Characters

| Method | Path | Purpose |
|---|---|---|
| POST | `/characters` | create a character for the current user (pick class + name) |
| GET | `/characters` | list current user's characters |
| GET | `/characters/{id}` | full character sheet (stats, skills, equipped items) |
| DELETE | `/characters/{id}` | soft-delete (sets `status='DELETED'`) — only if no active run |

### 5.2 Dungeons (catalog)

| Method | Path | Purpose |
|---|---|---|
| GET | `/dungeons` | list dungeon templates with difficulty + recommended_level |
| GET | `/dungeons/{id}` | single dungeon detail (rooms count, suggested party, sample loot) |

### 5.3 Runs

| Method | Path | Purpose |
|---|---|---|
| POST | `/runs` | start a new run. Body: `{character_id, dungeon_id}`. Rejects if character already has an `IN_PROGRESS` run (partial unique index). |
| GET | `/runs/{id}` | full run state — character hp, current room, alive monsters, current turn, last 10 action logs |
| GET | `/runs` | list current user's runs, filterable by `state` |
| POST | `/runs/{id}/abandon` | sets state=FAILED, ends_at=now |
| GET | `/runs/{id}/log` | paginated action log for this run |

### 5.4 Actions

All action routes share:
- Header `Idempotency-Key: <uuid>` **required** (see § 6.2).
- Body always includes `turn_number` — the client's view of which turn they think it is. If it doesn't match the server, return `409 TURN_OUT_OF_SYNC`. This is the Stripe-style idempotency model: [stripe.com/docs/api/idempotent_requests](https://docs.stripe.com/api/idempotent_requests).

| Method | Path | Body |
|---|---|---|
| POST | `/runs/{id}/actions/attack` | `{turn_number, target_monster_instance_id}` |
| POST | `/runs/{id}/actions/skill` | `{turn_number, skill_id, target_id, target_type}` |
| POST | `/runs/{id}/actions/item` | `{turn_number, inventory_item_id, target_id?}` |
| POST | `/runs/{id}/actions/defend` | `{turn_number}` — adds DEFENDING status until next player turn |
| POST | `/runs/{id}/actions/move` | `{turn_number}` — only legal if room cleared (no alive monsters) |
| POST | `/runs/{id}/actions/flee` | `{turn_number}` — chance-based, on success ends run as FAILED but keeps inventory |

### 5.5 Inventory & equipment

| Method | Path | Purpose |
|---|---|---|
| GET | `/characters/{id}/inventory` | items + equipped slots |
| POST | `/characters/{id}/inventory/equip` | `{inventory_item_id}` — only outside a run |
| POST | `/characters/{id}/inventory/unequip` | `{slot}` |
| POST | `/characters/{id}/inventory/drop` | `{inventory_item_id, quantity}` |
| POST | `/runs/{id}/loot/{loot_id}/claim` | pick up pending loot during a run (uses a turn? your call — document the choice) |

### 5.6 Shop

| Method | Path | Purpose |
|---|---|---|
| GET | `/shop` | listings |
| POST | `/shop/buy` | `{listing_id, quantity}` — transactional: deduct gold, decrement stock, add to inventory |
| POST | `/shop/sell` | `{inventory_item_id, quantity}` |

### 5.7 Leaderboard / stats

| Method | Path | Purpose |
|---|---|---|
| GET | `/leaderboard/{dungeon_id}` | top 100 by score, paginated |
| GET | `/leaderboard/{dungeon_id}/me` | current user's best for this dungeon + global rank |
| GET | `/stats/me` | aggregates: runs_completed, runs_failed, monsters_killed, total_xp |

> **Why no Redis here:** the global rank query is `SELECT count(*) FROM leaderboard_entries WHERE dungeon_id=? AND score > ?`. That's an index range scan every call. With Redis you'd use a sorted set (`ZRANK`) in O(log N). Run `EXPLAIN ANALYZE` after seeding 100k fake entries — note the latency. That number is your justification for Redis later.

---

## 6. Critical correctness rules

### 6.1 The "every action is one transaction" rule

Every action handler does, in order, in **one** `async with session.begin():` block:

1. `SELECT ... FROM dungeon_runs WHERE id=:id AND user_id=:uid FOR UPDATE` — locks the run row. Any concurrent action for the same run blocks here. (Postgres row locks: [docs § 13.3.2](https://www.postgresql.org/docs/current/explicit-locking.html#LOCKING-ROWS).)
2. Validate run state == `IN_PROGRESS`.
3. Load current PENDING turn row. Validate `turn.actor_type == PLAYER` and `turn.actor_id == character_id` and `turn.turn_number == request.turn_number`.
4. Validate the action itself (target exists, target alive, mp/cooldown/inventory available).
5. Apply mutations (hp changes, mp deduction, cooldowns, status effects, loot generation).
6. Insert `action_log` row.
7. Mark current turn `RESOLVED`.
8. Insert next PENDING turn row (next monster, or back to player, or none if room cleared and not last room).
9. If character_hp <= 0 -> set run state FAILED. If last room cleared -> COMPLETED + insert leaderboard_entry.
10. Commit.

If **any** step raises, the transaction rolls back and the world is unchanged. This is the entire reason this project exists.

### 6.2 Idempotency

Action requests can be retried by clients (mobile apps lose connection mid-attack). Without idempotency a retry would attack twice.

- Client sends `Idempotency-Key: <uuid>` header.
- Server, in the same transaction, attempts `INSERT INTO idempotency_keys (user_id, key, request_hash, response_json, status_code) VALUES (...)`.
- If the insert fails with unique violation, the existing row is returned verbatim — same body, same status. The action is **not** re-executed.
- Stripe model, see link above. Also see [IETF draft-ietf-httpapi-idempotency-key-header](https://datatracker.ietf.org/doc/html/draft-ietf-httpapi-idempotency-key-header).

> **Why no Redis here:** idempotency keys are usually cached in Redis with a TTL. In Postgres you'll need a periodic cleanup of `idempotency_keys` older than 24h. Write that cleanup as a SQL one-liner now; later when you add a real scheduler you'll appreciate the difference.

### 6.3 Concurrency protection — concrete example

Two browser tabs, same user, both POST `/runs/42/actions/attack` at the same millisecond.

1. Tab A's transaction acquires `FOR UPDATE` on `dungeon_runs` row 42.
2. Tab B's transaction blocks at the same `SELECT ... FOR UPDATE`.
3. Tab A validates the turn, applies damage, advances turn, commits.
4. Tab B unblocks. It re-reads the run row (it now has the new state). It checks `turn.turn_number` against the request and finds a mismatch. Returns `409 TURN_OUT_OF_SYNC`.

The row lock + the turn_number check are **both** required. The lock prevents interleaving; the turn_number check prevents Tab B from silently acting on the next turn that wasn't theirs to take.

### 6.4 Append-only logs

`action_logs` and `purchase_logs` rows are **never updated or deleted**. Enforce with a trigger:

```sql
CREATE OR REPLACE FUNCTION reject_modify() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'append-only table'; END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER action_logs_no_update BEFORE UPDATE OR DELETE
  ON action_logs FOR EACH ROW EXECUTE FUNCTION reject_modify();
```

Postgres triggers: [docs § 39](https://www.postgresql.org/docs/current/plpgsql-trigger.html).

### 6.5 Derived state — never trust the client, never duplicate the truth

`character.hp` and `monster_instance.current_hp` are the truth. Anything that depends on them (e.g. "is this monster alive") is a computed property, not a stored column. The one exception is `is_alive` on `monster_instances` because turn-skipping queries get noticeably faster with a partial index on it; document the trade-off in a comment on the column.

---

## 7. Damage / heal formulas (so the agent has something concrete to implement)

Pin these in `app/constants.py` and reference from services. Tune later.

```
basic_attack_damage = max(1, attacker.atk - defender.def // 2)
crit_chance         = 0.10                       # flat for MVP
crit_multiplier     = 2.0
heal_amount(skill)  = skill.base_heal + caster.level * 2
defending_modifier  = 0.5                        # incoming damage halved
```

XP curve: `xp_to_next(level) = 100 * level ** 1.5`. Reference for why level curves aren't linear: Schreiber & Romero, *Game Balance* (CRC Press, 2021), ch. 12.

---

## 8. Migrations & seeding

- Alembic for every schema change. One migration per logical change. `alembic revision --autogenerate` then **read the diff** before applying — autogenerate misses CHECK constraints, partial indexes, and triggers, all of which this project uses. SQLAlchemy docs are explicit: [Alembic autogenerate limitations](https://alembic.sqlalchemy.org/en/latest/autogenerate.html#what-does-autogenerate-detect-and-what-does-it-not-detect).
- Seeding script `scripts/seed.py` populates `character_classes`, `dungeons`, `rooms`, `monsters`, `items`, `skills`, `loot_tables`, `shop_listings`. Seeding is idempotent (UPSERT by name).

---

## 9. Error model

`app/errors.py`:

```python
class ErrorCode(str, Enum):
    NOT_YOUR_TURN          = "NOT_YOUR_TURN"
    TURN_OUT_OF_SYNC       = "TURN_OUT_OF_SYNC"
    RUN_NOT_ACTIVE         = "RUN_NOT_ACTIVE"
    TARGET_INVALID         = "TARGET_INVALID"
    TARGET_DEAD            = "TARGET_DEAD"
    INSUFFICIENT_MP        = "INSUFFICIENT_MP"
    SKILL_ON_COOLDOWN      = "SKILL_ON_COOLDOWN"
    ROOM_NOT_CLEARED       = "ROOM_NOT_CLEARED"
    REFRESH_REUSE_DETECTED = "REFRESH_REUSE_DETECTED"
    RATE_LIMITED           = "RATE_LIMITED"
    IDEMPOTENCY_CONFLICT   = "IDEMPOTENCY_CONFLICT"
    # ...
```

Each maps to an HTTP status. Response shape follows RFC 9457:

```json
{
  "type": "https://errors.dungeon.local/NOT_YOUR_TURN",
  "title": "Not your turn",
  "status": 409,
  "code": "NOT_YOUR_TURN",
  "detail": "Current turn belongs to monster_instance 17"
}
```

Document errors per route using FastAPI's `responses` parameter so OpenAPI shows them: [FastAPI Additional Responses](https://fastapi.tiangolo.com/advanced/additional-responses/).

---

## 10. Things deliberately left out (and why)

| Left out | Why | What you'd reach for later |
|---|---|---|
| Redis | Forces you to feel the cost of hot-row contention and per-request DB lookups | Caching, rate limit buckets, pub/sub for real-time |
| Background queue (Celery/RQ/arq) | Forces you to do cleanup and stat aggregation as endpoints or cron | Async loot rolls, email sends, scheduled run timeouts |
| WebSockets | Forces clients to poll, which exposes optimistic concurrency problems | Real-time turn notifications |
| Tests | MVP speed | pytest + pytest-asyncio, factory_boy, testcontainers-postgres |
| Multiplayer | Adds party state machine, vote-to-act, disconnect handling | Eventually the reason you need WebSockets |

Each of these will hurt at a predictable point. **Write down the request latency / line of code where it hurt** when you hit it. That notebook is the entire payoff of building it this way.

I am a junior engineer and this is my first time genuinely understanding this. Begin from the ground up and explain *everything*. Not "what the code does" — *why it works and why it is built this way*. Assume I know FastAPI and SQL. You may reference `docs/concepts/` for the deeper dives, but `junior.md` itself must be a complete, linear, beginning-to-end read.

---

## 11. Build order (suggested)

1. Project skeleton, config, db, alembic init.
2. `users`, `refresh_tokens`, `sessions`, auth routes (register/login/refresh/logout/me).
3. Static tables + seed script: classes, items, skills, dungeons, rooms, monsters.
4. `characters` CRUD + inventory tables.
5. `dungeon_runs`, `monster_instances`, `turns`, `action_logs`. `POST /runs` + `GET /runs/{id}`.
6. `POST /runs/{id}/actions/attack` end-to-end with the full transactional pattern. **Stop here and stress test it with two concurrent curls before moving on.**
7. Remaining actions (skill, item, defend, move, flee).
8. Idempotency + rate limiting.
9. Inventory equip/unequip, shop.
10. Leaderboard + stats.
11. Append-only triggers, CHECK constraints, partial indexes — go back and add the constraints you wish you'd had.

Step 11 being last is intentional. You will discover bugs when you add the constraints. Those bugs are the lesson.

---

## 12. References (single list, for the agent to pull from)

- PostgreSQL Explicit Locking — https://www.postgresql.org/docs/current/explicit-locking.html
- PostgreSQL Partial Indexes — https://www.postgresql.org/docs/current/indexes-partial.html
- PostgreSQL CHECK constraints — https://www.postgresql.org/docs/current/ddl-constraints.html
- PostgreSQL Triggers — https://www.postgresql.org/docs/current/plpgsql-trigger.html
- SQLAlchemy 2.0 async ORM — https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html
- Alembic autogenerate caveats — https://alembic.sqlalchemy.org/en/latest/autogenerate.html
- FastAPI Bigger Applications — https://fastapi.tiangolo.com/tutorial/bigger-applications/
- FastAPI Additional Responses — https://fastapi.tiangolo.com/advanced/additional-responses/
- Pydantic v2 — https://docs.pydantic.dev/latest/
- uv — https://docs.astral.sh/uv/
- RFC 7519 JWT — https://datatracker.ietf.org/doc/html/rfc7519
- RFC 7009 Token Revocation — https://datatracker.ietf.org/doc/html/rfc7009
- RFC 9457 Problem Details — https://datatracker.ietf.org/doc/html/rfc9457
- OAuth 2.0 Security BCP — https://datatracker.ietf.org/doc/html/draft-ietf-oauth-security-topics
- OWASP Password Storage — https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html
- Stripe Idempotent Requests — https://docs.stripe.com/api/idempotent_requests
- IETF Idempotency-Key header draft — https://datatracker.ietf.org/doc/html/draft-ietf-httpapi-idempotency-key-header
