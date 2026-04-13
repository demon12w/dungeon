"""Domain exceptions + error codes. RFC 9457 Problem Details shape."""

from enum import Enum

from fastapi import Request
from fastapi.responses import JSONResponse


class ErrorCode(str, Enum):
    # Auth
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    EMAIL_TAKEN = "EMAIL_TAKEN"
    REFRESH_REUSE_DETECTED = "REFRESH_REUSE_DETECTED"
    REFRESH_TOKEN_EXPIRED = "REFRESH_TOKEN_EXPIRED"
    REFRESH_TOKEN_INVALID = "REFRESH_TOKEN_INVALID"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    RATE_LIMITED = "RATE_LIMITED"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"

    # Character
    CHARACTER_NOT_FOUND = "CHARACTER_NOT_FOUND"
    CHARACTER_NAME_TAKEN = "CHARACTER_NAME_TAKEN"
    CHARACTER_IN_ACTIVE_RUN = "CHARACTER_IN_ACTIVE_RUN"
    CLASS_NOT_FOUND = "CLASS_NOT_FOUND"

    # Run
    RUN_NOT_FOUND = "RUN_NOT_FOUND"
    RUN_NOT_ACTIVE = "RUN_NOT_ACTIVE"
    ALREADY_IN_RUN = "ALREADY_IN_RUN"
    DUNGEON_NOT_FOUND = "DUNGEON_NOT_FOUND"

    # Turn / action
    NOT_YOUR_TURN = "NOT_YOUR_TURN"
    TURN_OUT_OF_SYNC = "TURN_OUT_OF_SYNC"
    TARGET_INVALID = "TARGET_INVALID"
    TARGET_DEAD = "TARGET_DEAD"
    INSUFFICIENT_MP = "INSUFFICIENT_MP"
    SKILL_ON_COOLDOWN = "SKILL_ON_COOLDOWN"
    ROOM_NOT_CLEARED = "ROOM_NOT_CLEARED"
    ITEM_NOT_FOUND = "ITEM_NOT_FOUND"

    # Shop
    INSUFFICIENT_GOLD = "INSUFFICIENT_GOLD"
    LISTING_NOT_FOUND = "LISTING_NOT_FOUND"
    OUT_OF_STOCK = "OUT_OF_STOCK"


_STATUS_MAP: dict[ErrorCode, int] = {
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.REFRESH_REUSE_DETECTED: 401,
    ErrorCode.REFRESH_TOKEN_EXPIRED: 401,
    ErrorCode.REFRESH_TOKEN_INVALID: 401,
    ErrorCode.EMAIL_TAKEN: 409,
    ErrorCode.SESSION_NOT_FOUND: 404,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.IDEMPOTENCY_CONFLICT: 409,
    ErrorCode.CHARACTER_NOT_FOUND: 404,
    ErrorCode.CHARACTER_NAME_TAKEN: 409,
    ErrorCode.CHARACTER_IN_ACTIVE_RUN: 409,
    ErrorCode.CLASS_NOT_FOUND: 404,
    ErrorCode.RUN_NOT_FOUND: 404,
    ErrorCode.RUN_NOT_ACTIVE: 409,
    ErrorCode.ALREADY_IN_RUN: 409,
    ErrorCode.DUNGEON_NOT_FOUND: 404,
    ErrorCode.NOT_YOUR_TURN: 409,
    ErrorCode.TURN_OUT_OF_SYNC: 409,
    ErrorCode.TARGET_INVALID: 400,
    ErrorCode.TARGET_DEAD: 400,
    ErrorCode.INSUFFICIENT_MP: 400,
    ErrorCode.SKILL_ON_COOLDOWN: 400,
    ErrorCode.ROOM_NOT_CLEARED: 400,
    ErrorCode.ITEM_NOT_FOUND: 404,
    ErrorCode.INSUFFICIENT_GOLD: 400,
    ErrorCode.LISTING_NOT_FOUND: 404,
    ErrorCode.OUT_OF_STOCK: 400,
}


class DomainException(Exception):
    def __init__(self, code: ErrorCode, detail: str | None = None):
        self.code = code
        self.status = _STATUS_MAP.get(code, 400)
        self.detail = detail or code.value.replace("_", " ").title()
        super().__init__(self.detail)

    def to_response(self) -> dict:
        return {
            "type": f"https://errors.dungeon.local/{self.code.value}",
            "title": self.code.value.replace("_", " ").title(),
            "status": self.status,
            "code": self.code.value,
            "detail": self.detail,
        }


async def domain_exception_handler(_request: Request, exc: DomainException) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.to_response())
