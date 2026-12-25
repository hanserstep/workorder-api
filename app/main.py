import os
import secrets
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import CurrentUser, dummy_hash, issue_token, passwords, unauthorized
from app.db import Asset, Base, DatabaseSession, Ticket, TicketEvent, User
from app.db import database_url, open_database, utc_timestamp
from app.schemas import AccessToken, Action, AssetView, EventView, Login
from app.schemas import TicketCreate, TicketPage, TicketStatus, TicketView, Transition

router = APIRouter()
transitions = {
    Action.CLAIM: (TicketStatus.OPEN, TicketStatus.IN_PROGRESS),
    Action.RESOLVE: (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED),
    Action.CLOSE: (TicketStatus.RESOLVED, TicketStatus.CLOSED),
}


@router.post("/auth/token", response_model=AccessToken, tags=["Authentication"])
def login(body: Login, request: Request, session: DatabaseSession):
    user = session.scalar(select(User).where(User.username == body.username))
    valid = passwords.verify(body.password, user.password_hash if user else dummy_hash)
    if not valid or user is None:
        raise unauthorized()
    return AccessToken(access_token=issue_token(user, request.app.state.jwt_secret))


@router.get("/assets", response_model=list[AssetView], tags=["Assets"])
def list_assets(session: DatabaseSession, _user: CurrentUser):
    return session.scalars(select(Asset).order_by(Asset.id)).all()


@router.post("/tickets", response_model=TicketView, status_code=201, tags=["Tickets"])
def create_ticket(body: TicketCreate, session: DatabaseSession, user: CurrentUser):
    if user.role != "reporter":
        raise HTTPException(403, "Only reporters can create tickets")
    if session.get(Asset, body.asset_id) is None:
        raise HTTPException(404, "Asset not found")

    ticket = Ticket(**body.model_dump(), reporter_id=user.id, status=TicketStatus.OPEN)
    session.add(ticket)
    session.flush()
    session.add(
        TicketEvent(ticket_id=ticket.id, actor_id=user.id, action="create", to_status=ticket.status)
    )
    session.commit()
    return ticket


@router.get("/tickets", response_model=TicketPage, tags=["Tickets"])
def list_tickets(
    session: DatabaseSession,
    user: CurrentUser,
    status: TicketStatus | None = None,
    asset_id: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    filters = []
    if user.role == "reporter":
        filters.append(Ticket.reporter_id == user.id)
    if status is not None:
        filters.append(Ticket.status == status)
    if asset_id is not None:
        filters.append(Ticket.asset_id == asset_id)

    total = session.scalar(select(func.count()).select_from(Ticket).where(*filters))
    tickets = session.scalars(
        select(Ticket).where(*filters).order_by(Ticket.id.desc()).offset(offset).limit(limit)
    ).all()
    return TicketPage(total=total, limit=limit, offset=offset, items=tickets)


def visible_ticket(session: Session, ticket_id: int, user: User) -> Ticket:
    ticket = session.get(Ticket, ticket_id)
    if ticket is None or (user.role == "reporter" and ticket.reporter_id != user.id):
        raise HTTPException(404, "Ticket not found")
    return ticket


@router.get("/tickets/{ticket_id}", response_model=TicketView, tags=["Tickets"])
def get_ticket(ticket_id: int, session: DatabaseSession, user: CurrentUser):
    return visible_ticket(session, ticket_id, user)


@router.get("/tickets/{ticket_id}/events", response_model=list[EventView], tags=["Tickets"])
def list_events(ticket_id: int, session: DatabaseSession, user: CurrentUser):
    visible_ticket(session, ticket_id, user)
    return session.scalars(
        select(TicketEvent).where(TicketEvent.ticket_id == ticket_id).order_by(TicketEvent.id)
    ).all()


@router.post("/tickets/{ticket_id}/transitions", response_model=TicketView, tags=["Tickets"])
def transition_ticket(
    ticket_id: int, body: Transition, session: DatabaseSession, user: CurrentUser
):
    ticket = visible_ticket(session, ticket_id, user)
    expected_status, next_status = transitions[body.action]
    conditions = [Ticket.id == ticket_id, Ticket.status == expected_status]
    changes = {"status": next_status, "updated_at": utc_timestamp()}

    if body.action == Action.CLOSE:
        if user.role != "reporter":
            raise HTTPException(403, "Only the reporter can close the ticket")
        conditions.append(Ticket.reporter_id == user.id)
    else:
        if user.role != "agent":
            raise HTTPException(403, "Only agents can claim or resolve tickets")
        if body.action == Action.CLAIM:
            changes["assignee_id"] = user.id
        else:
            if ticket.assignee_id is not None and ticket.assignee_id != user.id:
                raise HTTPException(403, "Only the assignee can resolve the ticket")
            conditions.append(Ticket.assignee_id == user.id)

    result = session.execute(update(Ticket).where(*conditions).values(**changes))
    if result.rowcount != 1:
        raise HTTPException(409, "This transition is not valid for the current ticket state")

    session.add(
        TicketEvent(
            ticket_id=ticket_id,
            actor_id=user.id,
            action=body.action,
            from_status=expected_status,
            to_status=next_status,
            note=body.note,
        )
    )
    session.commit()
    return ticket


def create_app(url: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = open_database(url or database_url())
        try:
            Base.metadata.create_all(engine)
            app.state.engine = engine
            app.state.jwt_secret = os.getenv("WORKORDER_JWT_SECRET") or secrets.token_hex(32)
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="资产工单管理 API", version="1.0.0", lifespan=lifespan)
    app.include_router(router)
    return app


app = create_app()
