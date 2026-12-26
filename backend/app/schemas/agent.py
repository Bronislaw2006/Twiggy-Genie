"""Validated request and response schemas for the website ordering assistant."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.order_preview import OrderPreviewRestaurant
from app.schemas.orders import OrderItem


class ConversationMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "model"]
    content: Annotated[str, Field(min_length=1, max_length=4000)]


class AgentChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, Field(min_length=1, max_length=2000)]
    history: Annotated[list[ConversationMessage], Field(max_length=20)] = Field(
        default_factory=list
    )


class OrderPreviewCard(BaseModel):
    preview_id: str
    restaurant: OrderPreviewRestaurant
    items: list[OrderItem]
    subtotal: str
    requires_additional_confirmation: bool
    expires_at: str


class AgentToolResult(BaseModel):
    name: str
    summary: str
    data: dict
    arguments: dict = Field(default_factory=dict)


class AgentChatResponse(BaseModel):
    reply: str
    tool_calls: list[AgentToolResult]


class WebsiteOrderConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preview_id: Annotated[str, Field(min_length=36, max_length=36)]


class WebsiteOrderConfirmationResponse(BaseModel):
    status: Literal["placed", "pending_review"]
    order_id: str | None
    approval_url: str | None
    restaurant: OrderPreviewRestaurant
    items: list[OrderItem]
    subtotal: str
    message: str
