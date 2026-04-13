"""Game tuning numbers. All balance constants live here."""

# --- Combat ---
CRIT_CHANCE = 0.10
CRIT_MULTIPLIER = 2.0
DEFENDING_MODIFIER = 0.5  # incoming damage halved

# --- Progression ---
XP_CURVE_BASE = 100
XP_CURVE_EXPONENT = 1.5  # xp_to_next(level) = 100 * level ** 1.5

# --- Flee ---
FLEE_BASE_CHANCE = 0.4

# --- Rate limiting ---
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_MAX_REQUESTS = 30

# --- Idempotency ---
IDEMPOTENCY_KEY_TTL_HOURS = 24


def basic_attack_damage(atk: int, defn: int) -> int:
    return max(1, atk - defn // 2)


def xp_to_next_level(level: int) -> int:
    return int(XP_CURVE_BASE * level**XP_CURVE_EXPONENT)


def heal_amount(base_heal: int, caster_level: int) -> int:
    return base_heal + caster_level * 2
