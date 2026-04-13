"""Pydantic v2 request/response models for auth."""

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    session_id: uuid.UUID


class UserResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    email: str
    status: str
    created_at: datetime


class SessionResponse(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    ip: str | None
    user_agent: str | None
    is_active: bool
    last_seen_at: datetime
    created_at: datetime


class MessageResponse(BaseModel):
    message: str
