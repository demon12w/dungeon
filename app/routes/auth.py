"""Auth routes: register, login, refresh, logout, logout-all, me, sessions."""

import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.errors import DomainException, ErrorCode
from app.models.auth import RefreshToken, Session, User
from app.schemas.auth import (
    LoginRequest,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    SessionResponse,
    TokenResponse,
    UserResponse,
)
from app.security import create_access_token, hash_password, verify_password
from app.config import settings

router = APIRouter(prefix="/auth", tags=["auth"])


def _hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _generate_refresh_token() -> str:
    return os.urandom(32).hex()


def _client_ip(request: Request) -> str | None:
    if request.client:
        return request.client.host
    return None


def _client_ua(request: Request) -> str | None:
    return request.headers.get("user-agent")


async def _create_session_and_tokens(
    db: AsyncSession, user: User, request: Request
) -> TokenResponse:
    session = Session(
        user_id=user.id,
        ip=_client_ip(request),
        user_agent=_client_ua(request),
    )
    db.add(session)
    await db.flush()

    raw_refresh = _generate_refresh_token()
    family_id = uuid.uuid4()
    refresh_row = RefreshToken(
        user_id=user.id,
        session_id=session.id,
        family_id=family_id,
        token_hash=_hash_refresh_token(raw_refresh),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        ip=_client_ip(request),
        user_agent=_client_ua(request),
    )
    db.add(refresh_row)

    access_token = create_access_token(user.id, session.id)
    await db.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        session_id=session.id,
    )


@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(body: RegisterRequest, request: Request, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise DomainException(ErrorCode.EMAIL_TAKEN, "Email already registered")

    user = User(email=body.email, password_hash=hash_password(body.password))
    db.add(user)
    await db.flush()

    return await _create_session_and_tokens(db, user, request)


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()
    if not user or not verify_password(body.password, user.password_hash):
        raise DomainException(ErrorCode.INVALID_CREDENTIALS, "Wrong email or password")

    return await _create_session_and_tokens(db, user, request)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(body: RefreshRequest, request: Request, db: AsyncSession = Depends(get_db)):
    token_hash = _hash_refresh_token(body.refresh_token)

    result = await db.execute(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )
    old_row = result.scalar_one_or_none()

    if not old_row:
        raise DomainException(ErrorCode.REFRESH_TOKEN_INVALID, "Refresh token not found")

    if old_row.expires_at < datetime.now(timezone.utc):
        raise DomainException(ErrorCode.REFRESH_TOKEN_EXPIRED, "Refresh token expired")

    # Reuse detection: if already used, nuke the entire family
    if old_row.is_used:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == old_row.family_id)
            .values(is_used=True)
        )
        await db.execute(
            update(Session)
            .where(Session.id == old_row.session_id)
            .values(is_active=False)
        )
        await db.commit()
        raise DomainException(ErrorCode.REFRESH_REUSE_DETECTED, "Refresh token reuse detected — session revoked")

    # Mark old token as used
    old_row.is_used = True

    # Issue new refresh token in same family
    raw_refresh = _generate_refresh_token()
    new_row = RefreshToken(
        user_id=old_row.user_id,
        session_id=old_row.session_id,
        family_id=old_row.family_id,
        token_hash=_hash_refresh_token(raw_refresh),
        parent_id=old_row.id,
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        ip=_client_ip(request),
        user_agent=_client_ua(request),
    )
    db.add(new_row)

    access_token = create_access_token(old_row.user_id, old_row.session_id)
    await db.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        session_id=old_row.session_id,
    )


@router.post("/logout", response_model=MessageResponse)
async def logout(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    token_hash = _hash_refresh_token(body.refresh_token)
    result = await db.execute(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    )
    row = result.scalar_one_or_none()

    if row:
        # Revoke entire family + session
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id)
            .values(is_used=True)
        )
        await db.execute(
            update(Session).where(Session.id == row.session_id).values(is_active=False)
        )
        await db.commit()

    # RFC 7009: silent success even if token already invalid
    return MessageResponse(message="Logged out")


@router.post("/logout-all", response_model=MessageResponse)
async def logout_all(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        update(Session).where(Session.user_id == user.id).values(is_active=False)
    )
    await db.execute(
        update(RefreshToken).where(RefreshToken.user_id == user.id).values(is_used=True)
    )
    await db.commit()
    return MessageResponse(message="All sessions revoked")


@router.get("/me", response_model=UserResponse)
async def me(user: User = Depends(get_current_user)):
    return user


@router.get("/sessions", response_model=list[SessionResponse])
async def list_sessions(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Session)
        .where(Session.user_id == user.id, Session.is_active == True)
        .order_by(Session.created_at.desc())
    )
    return result.scalars().all()


@router.delete("/sessions/{session_id}", response_model=MessageResponse)
async def revoke_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Session).where(Session.id == session_id, Session.user_id == user.id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise DomainException(ErrorCode.SESSION_NOT_FOUND)

    session.is_active = False
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.session_id == session_id)
        .values(is_used=True)
    )
    await db.commit()
    return MessageResponse(message="Session revoked")
