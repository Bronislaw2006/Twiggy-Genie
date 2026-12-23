from pydantic import BaseModel, EmailStr, Field, StrictBool, field_validator

from app.core.config import settings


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


class RegisterResponse(BaseModel):
    account: WebAccountResponse


class LoginResponse(BaseModel):
    account: WebAccountResponse
