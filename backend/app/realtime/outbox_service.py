import asyncio
from datetime import datetime, timezone
import logging
from typing import Any, Dict, List, Optional
import uuid
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.models.outbox import EventOutbox
from backend.app.realtime.connection_manager import broadcaster
from backend.app.realtime.events import RealtimeEventEnvelope

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class OutboxService:
    """
    Transactional Outbox Service for critical platform events.
    Guarantees at-least-once durable publication of lifecycle state transitions,
    administrative halt actions, and risk-policy modifications.
    """

    @classmethod
    async def record_event(
        cls,
        session: AsyncSession,
        event_type: str,
        stream_id: str,
        payload: Dict[str, Any],
        correlation_id: Optional[str] = None,
        source: str = "LOCAL_SIMULATION",
        source_type: str = "SIMULATION_ENGINE",
        occurred_at: Optional[datetime] = None,
    ) -> EventOutbox:
        """
        Atomically records an event in the transactional outbox table.
        Allocates a monotonically increasing sequence number within stream_id.
        """
        now = utc_now()
        event_time = occurred_at or now

        # Compute next sequence within stream_id using locked or aggregate query
        seq_stmt = (
            select(func.coalesce(func.max(EventOutbox.sequence), 0))
            .where(EventOutbox.stream_id == stream_id)
        )
        max_seq = (await session.execute(seq_stmt)).scalar() or 0
        next_seq = int(max_seq) + 1

        event_id = f"evt_{uuid.uuid4().hex[:16]}"

        outbox_row = EventOutbox(
            id=str(uuid.uuid4()),
            event_id=event_id,
            event_type=event_type,
            stream_id=stream_id,
            sequence=next_seq,
            source=source,
            source_type=source_type,
            correlation_id=correlation_id,
            payload=payload,
            status="PENDING",
            retry_count=0,
            published_at=None,
            created_at=now,
        )
        session.add(outbox_row)
        await session.flush()
        return outbox_row

    @classmethod
    async def publish_outbox_event(
        cls,
        session: AsyncSession,
        outbox_event: EventOutbox,
    ) -> bool:
        """Publishes a persisted outbox event to connected WebSocket clients and updates status."""
        try:
            now = utc_now()
            # Map stream_id to broadcast topic
            topic = outbox_event.stream_id.split(":")[0] if ":" in outbox_event.stream_id else outbox_event.stream_id

            await broadcaster.broadcast(
                topic=topic,
                event_type=outbox_event.event_type,
                payload=outbox_event.payload,
                correlation_id=outbox_event.correlation_id,
                stream_id=outbox_event.stream_id,
                source_type=outbox_event.source_type,
            )

            outbox_event.status = "PUBLISHED"
            outbox_event.published_at = now
            await session.flush()
            return True
        except Exception as e:
            logger.error("Failed to publish outbox event %s: %s", outbox_event.event_id, e)
            outbox_event.status = "FAILED"
            outbox_event.retry_count += 1
            await session.flush()
            return False

    @classmethod
    async def claim_pending_events(
        cls,
        session: AsyncSession,
        limit: int = 50,
        max_retries: int = 5,
    ) -> List[EventOutbox]:
        """Claims pending or retryable outbox events for publishing."""
        stmt = (
            select(EventOutbox)
            .where(
                EventOutbox.status.in_(["PENDING", "FAILED"]),
                EventOutbox.retry_count < max_retries,
            )
            .order_by(EventOutbox.created_at.asc())
            .limit(limit)
        )
        bind = session.bind
        dialect_name = getattr(bind.dialect, "name", "") if bind else ""
        if dialect_name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        else:
            stmt = stmt.with_for_update()
        result = await session.execute(stmt)
        return list(result.scalars().all())

    @classmethod
    async def dispatch_pending_events(
        cls,
        session: AsyncSession,
        limit: int = 50,
        max_retries: int = 5,
    ) -> int:
        """
        Dispatches claimed pending events to the broadcast manager.
        Returns number of successfully published events.
        """
        events = await cls.claim_pending_events(session=session, limit=limit, max_retries=max_retries)
        published_count = 0
        for event in events:
            success = await cls.publish_outbox_event(session=session, outbox_event=event)
            if success:
                published_count += 1
        await session.commit()
        return published_count

    @classmethod
    async def purge_published_events(
        cls,
        session: AsyncSession,
        older_than: datetime,
    ) -> int:
        """Purges old published events to bound outbox table storage."""
        from sqlalchemy import delete
        stmt = (
            delete(EventOutbox)
            .where(
                EventOutbox.status == "PUBLISHED",
                EventOutbox.published_at < older_than,
            )
        )
        result = await session.execute(stmt)
        await session.commit()
        return result.rowcount or 0

    @classmethod
    async def get_stream_events_since(
        cls,
        session: AsyncSession,
        stream_id: str,
        since_sequence: int = 0,
        limit: int = 100,
    ) -> List[EventOutbox]:
        """
        Retrieves durable stream events starting after since_sequence.
        Allows clients to resume or repair state without losing critical transitions.
        """
        stmt = (
            select(EventOutbox)
            .where(
                EventOutbox.stream_id == stream_id,
                EventOutbox.sequence > since_sequence,
            )
            .order_by(EventOutbox.sequence.asc())
            .limit(limit)
        )
        res = await session.execute(stmt)
        return list(res.scalars().all())
