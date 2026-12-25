from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class Action(StrEnum):
    CLAIM = "claim"
    RESOLVE = "resolve"
    CLOSE = "close"


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=128)


class AccessToken(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AssetView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class TicketCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    asset_id: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class Transition(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    action: Action
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def require_resolution_note(self):
        if self.action == Action.RESOLVE and not self.note:
            raise ValueError("A resolution note is required")
        return self


class TicketView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    asset_id: int
    title: str
    description: str
    status: TicketStatus
    reporter_id: int
    assignee_id: int | None
    created_at: str
    updated_at: str


class TicketPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[TicketView]


class EventView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: int
    action: str
    from_status: TicketStatus | None
    to_status: TicketStatus
    note: str
    created_at: str
