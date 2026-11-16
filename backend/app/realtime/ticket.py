from datetime import datetime, timedelta, timezone
import secrets
from typing import Tuple
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.models.ws_ticket import WebSocketTicket


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class WebSocketAuthError(Exception):
    """Raised when WebSocket ticket authentication or origin check fails."""
    pass


class WebSocketTicketService:
    """
    Cryptographic single-use ticket service for browser WebSocket connections.
    Eliminates long-lived access token exposure in URLs.
    Tickets expire in 60 seconds and are atomically consumed upon connection.
    """

    TICKET_EXPIRATION_SECONDS = 60

    @classmethod
    async def create_ticket(
        cls,
        session: AsyncSession,
        user_id: str,
        role: str,
    ) -> str:
        """Issues a short-lived single-use ticket for an authenticated user."""
        now = utc_now()
        expires_at = now + timedelta(seconds=cls.TICKET_EXPIRATION_SECONDS)
        ticket_str = f"wst_{secrets.token_urlsafe(32)}"

        ticket_record = WebSocketTicket(
            ticket=ticket_str,
            user_id=user_id,
            role=role,
            expires_at=expires_at,
            is_consumed=False,
            consumed_at=None,
            created_at=now,
        )
        session.add(ticket_record)
        await session.commit()
        return ticket_str

    @classmethod
    async def consume_ticket(
        cls,
        session: AsyncSession,
        ticket_str: str,
    ) -> Tuple[str, str]:
        """
        Atomically validates and consumes a single-use ticket.
        Rejects expired, replayed, or invalid tickets.
        Returns (user_id, role).
        """
        if not ticket_str or not ticket_str.startswith("wst_"):
            raise WebSocketAuthError("Invalid ticket format.")

        stmt = select(WebSocketTicket).where(WebSocketTicket.ticket == ticket_str).with_for_update()
        result = await session.execute(stmt)
        record = result.scalar_one_or_none()

        if not record:
            raise WebSocketAuthError("Ticket not found or invalid.")

        if record.is_consumed:
            raise WebSocketAuthError("Ticket has already been consumed (replay attempt rejected).")

        now = utc_now()
        expires_at = record.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if now > expires_at:
            raise WebSocketAuthError("Ticket has expired (lifetime: 60s).")

        # Atomically consume
        record.is_consumed = True
        record.consumed_at = now
        await session.commit()

        return record.user_id, record.role
