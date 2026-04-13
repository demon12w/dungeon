# Dungeon Backend — The Complete Guide for a Junior Engineer

> **Who this is for:** You know Python, you know FastAPI basics, you know SQL. What you don't know yet is *why* production backends are built the way they are. This document explains every architectural decision in this project — not what the code does, but why it works and why it's shaped this way.
>
> Read it top to bottom. Every section builds on the last.

---

## Table of Contents

1. [The One Idea Behind Everything](#1-the-one-idea-behind-everything)
2. [Project Layout — Why This Shape](#2-project-layout--why-this-shape)
3. [The Database Is the Only Source of Truth](#3-the-database-is-the-only-source-of-truth)
4. [Config and Environment](#4-config-and-environment)
5. [The Async Engine and Sessions](#5-the-async-engine-and-sessions)
6. [Authentication — Why It's This Complicated](#6-authentication--why-its-this-complicated)
7. [Templates vs. Instances — The Most Important Modeling Idea](#7-templates-vs-instances--the-most-important-modeling-idea)
8. [State Machines — Making Illegal States Unrepresentable](#8-state-machines--making-illegal-states-unrepresentable)
9. [The Transaction — The Entire Reason This Project Exists](#9-the-transaction--the-entire-reason-this-project-exists)
10. [Row-Level Locking — How We Handle Concurrency](#10-row-level-locking--how-we-handle-concurrency)
11. [Turn Enforcement — The Partial Unique Index Trick](#11-turn-enforcement--the-partial-unique-index-trick)
12. [The Combat Service — Reading the Core Code](#12-the-combat-service--reading-the-core-code)
13. [Idempotency — Why "At Least Once" Isn't Enough](#13-idempotency--why-at-least-once-isnt-enough)
14. [Append-Only Tables — A Tiny Audit System](#14-append-only-tables--a-tiny-audit-system)
15. [Why No Redis (Yet)](#15-why-no-redis-yet)
16. [The Seed Script — Idempotent by Design](#16-the-seed-script--idempotent-by-design)
17. [Alembic Migrations — What Autogenerate Misses](#17-alembic-migrations--what-autogenerate-misses)
18. [Error Handling — RFC 9457 Problem Details](#18-error-handling--rfc-9457-problem-details)
19. [Running the Project](#19-running-the-project)
20. [Where It Will Hurt — Your Learning Roadmap](#20-where-it-will-hurt--your-learning-roadmap)

---

## 1. The One Idea Behind Everything

This entire project is built around a single principle:

> **Every game action is one database transaction. If any step fails, nothing changes.**

That's it. Every design decision in this codebase — the locking, the state machines, the turn system, the fact that we don't use Redis — flows from that one rule.

Why does this matter? In a game, a player attacks a monster. That attack needs to:
- Verify it's actually the player's turn
- Check the monster is alive
- Calculate damage
- Reduce the monster's HP
- Maybe kill it (grant XP, generate loot)
- Log the action
- Advance to the next turn

If step 5 succeeds but step 7 fails, the monster is dead but nobody knows whose turn it is. The game state is corrupted. In a real production system, "partially applied operations" are the #1 source of bugs that are impossible to reproduce and impossible to fix.

A database transaction guarantees: **all of it happens, or none of it happens.** The database itself enforces this. Not your code. Not a try/catch. The database engine.

---

## 2. Project Layout — Why This Shape

```
dungeon/
  app/
    main.py          ← App factory. Creates FastAPI, wires routers, registers error handlers.
    config.py        ← One place for all env vars. Uses pydantic-settings.
    database.py      ← Engine, session factory, Base class. Three things, one file.
    deps.py          ← FastAPI dependencies (get_current_user). Shared across all routes.
    security.py      ← Password hashing + JWT. Pure functions, no DB access.
    errors.py        ← DomainException + ErrorCode enum. Every error in the system, one file.
    constants.py     ← Game balance numbers. Damage formulas, XP curves.
    models/          ← SQLAlchemy table definitions. The shape of the database.
    schemas/         ← Pydantic models. The shape of the API.
    routes/          ← HTTP handlers. Thin — they call services.
    services/        ← Business logic. The combat engine lives here.
  alembic/           ← Database migrations.
  scripts/           ← One-off scripts (seed data).
```

**Why separate models from schemas?**

Models describe what's *in the database*. Schemas describe what the *API accepts and returns*. These are different things. A `User` model has a `password_hash` field — you never, ever want that in an API response. A `CreateCharacterRequest` schema has fields the client sends — they don't map 1:1 to columns.

Mixing these is one of the most common mistakes in FastAPI projects. You end up with one class trying to serve two masters, and eventually you either leak sensitive data or can't evolve your API without migrating your database.

**Why separate routes from services?**

Routes handle HTTP concerns: parsing the request, returning the response, status codes. Services handle domain logic: "what does an attack actually do?" This separation means:

1. You can change the HTTP interface without touching game logic
2. You can read the game logic without wading through HTTP boilerplate
3. If you later add WebSockets, the same service function works — you just call it from a different handler

---

## 3. The Database Is the Only Source of Truth

There is no in-memory game state in this project. No `game_state = {}` dictionary sitting in a global variable. No cache. The database holds everything.

This sounds obvious, but most tutorial projects don't do this. They keep game state in memory and use the database as a backup. That works fine — until:

- The server restarts (state lost)
- You run two server instances (they have different state)
- A request crashes halfway through (state is corrupted)

By making Postgres the single source of truth:
- Server restarts are free. All state survives.
- You can run 10 server instances. They all read/write the same DB.
- Crashes are free. Uncommitted transactions are automatically rolled back.

**The cost:** every operation hits the database. You'll feel this. That's the point.

---

## 4. Config and Environment

```python
# app/config.py
class Settings(BaseSettings):
    model_config = {"env_file": ".env"}
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/dungeon"
    JWT_SECRET_KEY: str = "dev-secret-change-me-in-production"
    ...
```

`pydantic-settings` reads from environment variables first, `.env` file second, defaults third. This matters because:

- **In development:** you use `.env` (never committed to git — check `.gitignore`)
- **In production:** you set real env vars (through Docker, Kubernetes, etc.)
- **The code is identical in both cases.** No `if environment == "prod"` conditionals.

The `DATABASE_URL` uses `postgresql+asyncpg://` — that prefix tells SQLAlchemy to use the async `asyncpg` driver instead of the synchronous `psycopg2`. This is required for our async FastAPI setup.

---

## 5. The Async Engine and Sessions

```python
# app/database.py
engine = create_async_engine(settings.DATABASE_URL)
async_session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
```

**Why `expire_on_commit=False`?**

By default, SQLAlchemy "expires" all loaded objects after a commit — meaning the next time you access an attribute, it fires a new SQL query to reload it. In async code, this causes a `MissingGreenlet` error because the implicit lazy load isn't supported. Setting `expire_on_commit=False` means objects keep their values after commit. If you need fresh data, you call `await db.refresh(obj)` explicitly.

**Why `get_db()` is a generator dependency:**

```python
async def get_db() -> AsyncGenerator[AsyncSession]:
    async with async_session_maker() as session:
        yield session
```

FastAPI calls this once per request. The `async with` ensures the session is properly closed when the request ends — even if an exception is thrown. This is the "unit of work" pattern: one request, one session, one connection.

---

## 6. Authentication — Why It's This Complicated

You might wonder: why not just use a JWT and call it done? Because JWTs alone have a critical problem: **you can't revoke them.** A JWT is valid until it expires. If a user's account is compromised, you can't force-logout that session until the token naturally expires.

Our auth system has three layers:

### Layer 1: Password Hashing (Argon2id)

```python
# app/security.py
ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
```

We hash passwords with Argon2id — not bcrypt, not SHA256. Why?

- **SHA256** is fast. That's bad. An attacker with a GPU can try billions of hashes per second.
- **bcrypt** is slow (good), but only uses CPU. Modern attackers use GPUs.
- **Argon2id** is slow AND memory-hard. It forces the attacker to allocate 19 MB of RAM per guess. GPUs have fast cores but limited per-core memory, so Argon2id is specifically designed to resist GPU attacks.

The parameters `(time_cost=2, memory_cost=19456, parallelism=1)` are the OWASP minimum. In production, you'd tune these up until hashing takes ~1 second on your server.

### Layer 2: Access + Refresh Tokens

- **Access token:** a JWT, 15 minutes, used for every API call. Short-lived so if it leaks, the damage window is small.
- **Refresh token:** a random 256-bit string (not a JWT), stored *hashed* in the database. Lives 30 days. Used only to get new access tokens.

Why is the refresh token not a JWT? Because we need to revoke it. JWTs are stateless — you can't "delete" a JWT. But a database row, you can mark as used. So refresh tokens are just random values where the hash lives in `refresh_tokens` table.

Why store the *hash* instead of the raw token? Same reason you hash passwords: if the database leaks, the attacker gets hashes, not tokens. They can't use a hash to refresh a session.

### Layer 3: Refresh Rotation with Reuse Detection

This is the subtle part. When a client refreshes:

1. Client sends refresh token R1
2. Server marks R1 as `is_used = true`
3. Server issues new token R2 (same `family_id`)
4. Client now uses R2

But what if an attacker stole R1 before the client used it?

- Client refreshes with R1 → gets R2. R1 is marked used.
- Attacker tries R1 → **R1 is already used!** Server detects reuse.
- Server nukes the entire `family_id` — all tokens in that chain are invalidated.
- Both the attacker AND the legitimate user are forced to re-login.

This is harsh (the real user gets kicked out), but it's the only safe response. You can't tell who's the attacker and who's the real user. By killing the family, you guarantee the attacker can't maintain access.

This is the OAuth BCP §2.2.2 "automatic reuse detection" pattern. The `family_id` column is what makes it work — it groups all tokens that descended from the same login event.

### Sessions Table

Each login creates a `sessions` row with IP, user agent, and timestamp. This lets users see "where am I logged in?" and revoke specific sessions. The access token JWT includes a `sid` (session ID) claim — on every request, we check that the session is still active. This is how we achieve "instant revocation" despite using JWTs.

---

## 7. Templates vs. Instances — The Most Important Modeling Idea

Look at the table list. There are two kinds of tables:

**Template tables** (static, seeded, never modified by gameplay):
- `monsters` — "a Goblin has 30 HP, 8 ATK, 3 DEF"
- `items` — "an Iron Sword gives +5 ATK"
- `dungeons`, `rooms`, `skills`, `character_classes`

**Instance tables** (created per-run, modified by gameplay):
- `monster_instances` — "this specific Goblin in run #42 currently has 15 HP"
- `inventory_items` — "this character has 3 Health Potions"
- `dungeon_runs`, `turns`, `action_logs`

Why does this matter? Imagine you have one `monsters` table and you store the current HP there. Now:

1. Player A is fighting a Goblin (HP = 15)
2. You decide to rebalance Goblins from 30 HP to 40 HP
3. Player A's in-progress fight now has a Goblin with ... 15/40 HP? 15/30 HP?

By separating templates from instances:
- You change `monsters.base_hp` from 30 to 40
- Player A's `monster_instances` row still says `max_hp=30, current_hp=15`
- New runs use the updated template. Old runs are unaffected.

This is exactly how Path of Exile, Diablo, and every serious game backend handles it. Eric Evans calls this the distinction between "entities" (things with identity and lifecycle) and "value objects" (immutable definitions).

The `run_rooms` table exists for the same reason — it's a *snapshot* of the dungeon layout at the time the run started. If you edit the dungeon template later, existing runs don't break.

---

## 8. State Machines — Making Illegal States Unrepresentable

A dungeon run has a `state` column with exactly four values:

```
WAITING → IN_PROGRESS → COMPLETED
                ↓
              FAILED
```

This is enforced in **two places**:

1. **In code:** the service functions check `run.state == "IN_PROGRESS"` before doing anything
2. **In the database:** a CHECK constraint prevents any other value from being stored

```sql
CHECK (state IN ('WAITING', 'IN_PROGRESS', 'COMPLETED', 'FAILED'))
```

Why both? Because code has bugs. If a bug in your service layer tries to set `state = "BANANA"`, the database rejects it. The CHECK constraint is your safety net — it makes the impossible state literally impossible at the storage level.

The same pattern applies to `turns.state` (`PENDING` / `RESOLVED`), `users.status` (`ACTIVE` / `BANNED` / `DELETED`), and others.

**A state machine is just a column with constrained values and constrained transitions.** That's all it is. You don't need a library. You need a CHECK constraint and an if-statement.

---

## 9. The Transaction — The Entire Reason This Project Exists

Here's what happens when a player attacks a monster. All of this is one transaction:

```python
# Pseudocode of what app/services/combat.py does

async with db.begin():                    # ← Transaction starts

    # 1. Lock the run (explained in next section)
    run = SELECT ... FROM dungeon_runs WHERE id=? FOR UPDATE

    # 2. Validate state
    assert run.state == "IN_PROGRESS"

    # 3. Load + validate turn
    turn = SELECT ... FROM turns WHERE run_id=? AND state='PENDING'
    assert turn.actor_type == "PLAYER"
    assert turn.turn_number == request.turn_number

    # 4. Validate target
    monster = SELECT ... FROM monster_instances WHERE id=?
    assert monster.is_alive

    # 5. Apply damage
    monster.current_hp -= damage
    if monster.current_hp <= 0:
        monster.is_alive = False
        character.xp += monster.xp_reward

    # 6. Log
    INSERT INTO action_logs (...)

    # 7. Resolve turn
    turn.state = "RESOLVED"

    # 8. Create next turn
    INSERT INTO turns (actor_type='MONSTER', ...)

    # 9. Check end conditions
    if character.hp <= 0: run.state = "FAILED"

    # COMMIT                               # ← Everything persists at once
```

If step 5 succeeds but step 7 crashes — **the entire transaction rolls back.** The monster's HP goes back to what it was. The XP is not granted. The action log is not written. The world is exactly as it was before the request arrived.

This is why the spec says "the transaction is the entire reason this project exists." Every tutorial teaches you try/catch. Almost no tutorial teaches you to think transactionally — to structure your code so that partial failure is physically impossible.

---

## 10. Row-Level Locking — How We Handle Concurrency

Imagine two browser tabs, same user, both clicking "Attack" at the same instant.

Without locking:
1. Tab A reads: monster HP = 30
2. Tab B reads: monster HP = 30
3. Tab A applies 10 damage: sets HP = 20
4. Tab B applies 10 damage: sets HP = 20 (should be 10!)

This is the "lost update" problem. Tab B's read is stale by the time it writes.

Our solution:

```python
run = await db.execute(
    select(DungeonRun)
    .where(DungeonRun.id == run_id)
    .with_for_update()  # ← This is the key
)
```

`SELECT ... FOR UPDATE` does two things:
1. Reads the row
2. **Acquires an exclusive lock on that row until the transaction ends**

Now what happens with two tabs:
1. Tab A acquires the lock on `dungeon_runs` row 42
2. Tab B tries to acquire the same lock — **it blocks** (waits)
3. Tab A finishes its transaction, commits, releases the lock
4. Tab B unblocks, re-reads the row (now with updated state)
5. Tab B checks `turn_number` — it doesn't match the request → returns `409 TURN_OUT_OF_SYNC`

The lock prevents interleaving. The turn_number check prevents Tab B from silently acting on a turn that's no longer current. Both are required.

**Why lock `dungeon_runs` and not `monster_instances`?** Because one run is a single unit of game state. If you lock individual monsters, you can still have race conditions between "check if monster is alive" and "check whose turn it is." By locking the run row, you serialize ALL operations for that run. Coarse-grained, but correct.

---

## 11. Turn Enforcement — The Partial Unique Index Trick

The spec demands: there is **never** more than one PENDING turn per run. This prevents a bug where two turns are both "waiting" and both get acted on.

We enforce this with a partial unique index:

```sql
CREATE UNIQUE INDEX one_pending_turn_per_run
  ON turns (run_id) WHERE state = 'PENDING';
```

What this does: among all rows where `state = 'PENDING'`, the `run_id` must be unique. There can be thousands of RESOLVED turns for run #42, but only one PENDING turn.

If a bug in the code tries to insert a second PENDING turn for the same run, Postgres raises a unique violation error. The transaction rolls back. The bug is caught at the database level, not in your if-statements.

This is a *partial* index because it only covers rows matching the WHERE clause. It's a Postgres-specific feature (not available in MySQL). It's also extremely efficient — the index only contains PENDING turns, which is a tiny subset of all turns.

A similar partial index exists for `dungeon_runs`:

```sql
CREATE UNIQUE INDEX one_active_run_per_character
  ON dungeon_runs (character_id) WHERE state IN ('WAITING', 'IN_PROGRESS');
```

This prevents a character from being in two dungeons at once — enforced by the database, not just by code.

---

## 12. The Combat Service — Reading the Core Code

Open `app/services/combat.py`. This is the heart of the project. Here's how to read it:

### `_lock_run()`
Acquires the FOR UPDATE lock and validates state. Every action calls this first. If it fails, nothing else runs.

### `_get_pending_turn()`
Finds the PENDING turn and validates three things:
- It's a PLAYER turn (not a monster's turn)
- It belongs to the right character
- The turn_number matches what the client sent

If any fail, you get `NOT_YOUR_TURN` or `TURN_OUT_OF_SYNC`.

### `_advance_turn()`
After a player acts, this decides what happens next:
- **Character died?** → Run state = FAILED. No next turn.
- **All monsters dead?** → Mark room cleared. Was it the last room? If yes → COMPLETED + leaderboard entry. If no → player gets another turn (to use MOVE).
- **Monsters still alive?** → Create a MONSTER turn for each alive monster, then a PLAYER turn after.

### `_process_monster_turns()`
After advancing the turn, if the next turns are MONSTER turns, we auto-resolve them immediately. Each monster attacks the player. The client doesn't need to poll for monster actions — they happen in the same request.

This is a design choice. The alternative would be to return after the player's action and make the client poll for each monster's turn. We chose synchronous resolution because it's simpler and there's no multiplayer (no other player needs to see monster turns happen in real-time).

### `execute_attack()`
The full flow: lock → validate turn → validate target → calculate damage (with crit chance) → apply damage → maybe kill monster (XP + loot) → log → resolve turn → advance → process monster turns.

All in one function. All in one transaction (the caller commits).

---

## 13. Idempotency — Why "At Least Once" Isn't Enough

A mobile player attacks. The request goes out. The server processes it. The response is sent back. But the player's phone enters a tunnel — the response never arrives. The client retries.

Without idempotency, the attack is processed twice. The monster takes double damage. Or worse, the first attack killed it and the second attack fails with "target dead" even though the player only pressed the button once.

The solution: the client sends an `Idempotency-Key` header (a UUID). The server:

1. Tries to INSERT into `idempotency_keys` with that key
2. If the INSERT succeeds → this is a new request, process it normally
3. If the INSERT fails (unique violation) → this is a retry, return the saved response verbatim

The saved response includes the status code and JSON body, so the retry looks exactly like the original. The client can't tell the difference. The action is applied exactly once.

This is the same pattern Stripe uses for payment processing. When money is involved, "oops we charged you twice" is unacceptable. Game actions aren't money, but the principle is the same: exactly-once semantics at the application layer.

The `idempotency_keys` table needs periodic cleanup (they're useless after 24h). In a production system, you'd use a scheduled job. Here, it's a SQL one-liner:

```sql
DELETE FROM idempotency_keys WHERE created_at < now() - interval '24 hours';
```

---

## 14. Append-Only Tables — A Tiny Audit System

`action_logs` and `purchase_logs` are **never updated or deleted.** This is enforced by a database trigger:

```sql
CREATE TRIGGER action_logs_no_update
BEFORE UPDATE OR DELETE ON action_logs
FOR EACH ROW EXECUTE FUNCTION reject_modify();
```

If any code tries to UPDATE or DELETE from these tables, Postgres raises an exception. The transaction rolls back.

Why? These are audit logs. If a player disputes "I never sold that sword," you need an immutable record. If someone can UPDATE a log row, it's not an audit log anymore — it's just a table.

This is a common pattern in financial systems: the transaction ledger is append-only. You don't delete a payment — you add a refund entry. The complete history is always preserved.

---

## 15. Why No Redis (Yet)

This project deliberately avoids Redis. Here's where you'll feel the pain:

### Rate Limiting
`rate_limit_buckets` is a Postgres table. Every authenticated request does a `SELECT ... FOR UPDATE` on this table to check the rate limit. That's a database round-trip for every single request, contending on a hot row.

With Redis: `INCR rate:user:123` — in-memory, sub-millisecond, no lock contention.

### Idempotency Keys
Same story. Every action request inserts into or checks `idempotency_keys`. That's a database write (or conflict check) for an operational concern that has nothing to do with game state.

With Redis: `SET idem:key NX EX 86400` — one command, auto-expires, no cleanup job needed.

### Leaderboard
The "my rank" query is:
```sql
SELECT count(*) FROM leaderboard_entries WHERE dungeon_id = ? AND score > my_score;
```

That's an index scan proportional to the number of entries above you. With 100k entries, this gets slow.

With Redis: `ZRANK leaderboard:dungeon_id my_entry` — O(log N), always fast.

### The Lesson
Run `EXPLAIN ANALYZE` on these queries after seeding 100k fake entries. Note the latency. That number is your justification for Redis. You're not guessing "we might need Redis" — you have measurements proving it.

---

## 16. The Seed Script — Idempotent by Design

`scripts/seed.py` populates all static game data. Key design choice: it uses UPSERT (insert or update) keyed by `name`:

```python
async def upsert_by_name(session, model, data):
    result = await session.execute(select(model).where(model.name == data["name"]))
    existing = result.scalar_one_or_none()
    if existing:
        for k, v in data.items():
            setattr(existing, k, v)
        return existing
    obj = model(**data)
    session.add(obj)
    return obj
```

You can run this script 100 times. The first time it inserts. Every subsequent time it updates. No duplicates, no errors.

Why does this matter? Because in development, you'll run it constantly. You'll tweak monster stats, add items, rebalance dungeons. An idempotent seed script means you never need to "reset the database" — you just re-run the script and it converges to the desired state.

---

## 17. Alembic Migrations — What Autogenerate Misses

Alembic can look at your SQLAlchemy models and auto-generate migration scripts. But it misses critical things that this project uses:

- **CHECK constraints** (`state IN ('WAITING', 'IN_PROGRESS', ...)`)
- **Partial indexes** (`WHERE state = 'PENDING'`)
- **Triggers** (the append-only enforcement)

That's why our initial migration in `alembic/versions/` is hand-written. It includes every CHECK constraint, every partial index, every trigger. Autogenerate is a starting point, not the final answer. **Always read the generated migration before running it.**

The migration also includes a proper `downgrade()` that drops everything in reverse dependency order. This matters for development — you need to be able to roll back cleanly.

---

## 18. Error Handling — RFC 9457 Problem Details

Every error in the system is a `DomainException` with an `ErrorCode`:

```python
raise DomainException(ErrorCode.TURN_OUT_OF_SYNC, "Expected turn 5, got 3")
```

This gets caught by a global exception handler and turned into a JSON response:

```json
{
  "type": "https://errors.dungeon.local/TURN_OUT_OF_SYNC",
  "title": "Turn Out Of Sync",
  "status": 409,
  "code": "TURN_OUT_OF_SYNC",
  "detail": "Expected turn 5, got 3"
}
```

This follows RFC 9457 (Problem Details for HTTP APIs). The `code` field is machine-readable (clients can switch on it). The `detail` field is human-readable (for debugging). The `type` field is a stable URI (for documentation linking).

Why not just return `{"error": "something went wrong"}`? Because:
1. Clients need to distinguish between "wrong turn" and "monster dead" to show different UI
2. A structured error format means every error in the system looks the same
3. The `_STATUS_MAP` dict centralizes HTTP status code assignment — you never accidentally return a 400 when you meant 409

---

## 19. Running the Project

### Prerequisites
- Python 3.12+
- PostgreSQL running locally
- `uv` package manager

### Setup

```bash
# Create the database
createdb dungeon

# Install dependencies
uv sync

# Run migrations
uv run alembic upgrade head

# Seed game data
uv run python -m scripts.seed

# Start the server
uv run python main.py
```

The server starts at `http://localhost:8000`. OpenAPI docs at `http://localhost:8000/docs`.

### Typical gameplay flow

```
1. POST /auth/register          → get access token
2. POST /characters             → create a Warrior
3. GET  /dungeons               → see available dungeons
4. POST /runs                   → start Goblin Cave run
5. GET  /runs/{id}              → see current room, monsters, whose turn
6. POST /runs/{id}/actions/attack → attack a monster
   (response includes monster turns that auto-resolved)
7. Repeat 5-6 until room cleared
8. POST /runs/{id}/actions/move → go to next room
9. Continue until dungeon complete or character dies
```

---

## 20. Where It Will Hurt — Your Learning Roadmap

This project is designed to hurt in specific places. Here's what to watch for:

| When | What hurts | What you'll reach for |
|---|---|---|
| Rate limiting under load | `rate_limit_buckets` becomes the most contended row | Redis `INCR` |
| Leaderboard with 100k+ entries | Rank query gets slow | Redis sorted sets (`ZRANK`) |
| Server restart during a run | Nothing breaks (DB is truth), but reconnection UX is terrible | WebSockets |
| Two players want to play together | Entire turn system assumes one player | Multiplayer state machine, party system |
| Idempotency keys pile up | Table grows forever without cleanup | Scheduled job (cron, Celery beat) |
| Action latency in big rooms | Locking one row serializes all requests for a run | Read replicas, optimistic locking |

**When you hit these pain points, write down the exact query or line of code that hurt, and the latency you measured.** That notebook — "I needed Redis because query X took 450ms at 100k rows" — is worth more than any architecture document. It's *evidence-based* infrastructure planning, not guessing.

---

## Summary

This project teaches you to think in transactions, not in request handlers. The database is the source of truth, the lock is the concurrency control, the CHECK constraint is the safety net, and the trigger is the audit system. Everything else — FastAPI, Pydantic, JWT — is just plumbing to get requests to and from the database.

When someone says "use Redis for that," you now know exactly which "that" they mean, because you've felt the specific pain that Redis solves. That's the entire point.
