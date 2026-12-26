from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool, field_validator

from app.core.config import settings
from app.schemas.eval import DietLiteral


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def password_length_policy(cls, value: str) -> str:
        if not settings.PASSWORD_MIN_LENGTH <= len(value) <= settings.PASSWORD_MAX_LENGTH:
            raise ValueError("Password does not meet the configured length policy")
        return value


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def password_length_policy(cls, value: str) -> str:
        if len(value) > settings.PASSWORD_MAX_LENGTH:
            raise ValueError("Password does not meet the configured length policy")
        return value


class PairingCodeRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class PairingCodeResponse(BaseModel):
    code: str
    expires_in_seconds: int


class UnlinkAccountRequest(BaseModel):
    confirm: StrictBool


class WebAccountResponse(BaseModel):
    id: str
    email: str
    linked: bool


class MCPIdentityProfileRequest(BaseModel):
    diet: DietLiteral
    allergens: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list
    )
    city: str = Field(min_length=1, max_length=128)
    budget: int | None = Field(default=None, gt=0)

    @field_validator("city")
    @classmethod
    def city_not_blank(cls, value: str) -> str:
        city = value.strip()
        if not city:
            raise ValueError("city must not be blank")
        return city


class MCPTokenCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: MCPIdentityProfileRequest | None = None


class MCPTokenMetadata(BaseModel):
    id: str
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None

    model_config = {"from_attributes": True}


class MCPTokenCreateResponse(MCPTokenMetadata):
    token: str


class MCPTokenListResponse(BaseModel):
    tokens: list[MCPTokenMetadata]


class RegisterResponse(BaseModel):
    account: WebAccountResponse


class LoginResponse(BaseModel):
    account: WebAccountResponse
