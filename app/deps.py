"""FastAPI dependencies: auth, current_user, current_character."""

import uuid

import jwt
from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.errors import DomainException, ErrorCode
from app.models.auth import User, Session
from app.security import decode_access_token


async def get_current_user(
    authorization: str = Header(..., alias="Authorization"),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not authorization.startswith("Bearer "):
        raise DomainException(ErrorCode.INVALID_CREDENTIALS, "Missing Bearer token")

    token = authorization[7:]
    try:
        payload = decode_access_token(token)
    except jwt.PyJWTError:
        raise DomainException(ErrorCode.INVALID_CREDENTIALS, "Invalid or expired token")

    user_id = uuid.UUID(payload["sub"])
    session_id = uuid.UUID(payload["sid"])

    # Verify session is still active
    sess = await db.get(Session, session_id)
    if not sess or not sess.is_active or sess.user_id != user_id:
        raise DomainException(ErrorCode.INVALID_CREDENTIALS, "Session revoked")

    user = await db.get(User, user_id)
    if not user or user.status != "ACTIVE":
        raise DomainException(ErrorCode.INVALID_CREDENTIALS, "User not found or inactive")

    return user
