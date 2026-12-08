"""Module 2 / Feature 6 - Queue-Aware Entry Slot Allocator.

Slot generation, fill-in-order allocation, and race-safe slot changes using the
existing EntrySlotConfig, EntrySlot, and EntrySlotAssignment models.
"""
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import (
    EntrySlot,
    EntrySlotAssignment,
    EntrySlotConfig,
    SessionRegistration,
    Ticket,
    VenueNode,
)
from app.models import Session as EventSession
from app.models.enums import TicketStatus, VenueNodeKind


def get_or_create_entrance_node(db: Session, event_id: int, name: str | None) -> VenueNode | None:
    """Resolve or create an entrance VenueNode for the event when a name is given."""
    clean = (name or "").strip()
    if not clean:
        return None
    existing = db.scalar(
        select(VenueNode).where(VenueNode.event_id == event_id, VenueNode.name == clean)
    )
    if existing:
        return existing
    node = VenueNode(event_id=event_id, name=clean, kind=VenueNodeKind.ENTRANCE)
    db.add(node)
    db.flush()
    return node


def generate_slots(db: Session, config: EntrySlotConfig) -> list[EntrySlot]:
    """Slice [window_start, window_end] into fixed-length EntrySlot rows."""
    if config.window_end <= config.window_start:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "window_end must be after window_start",
        )
    step = timedelta(minutes=config.slot_minutes)
    slots: list[EntrySlot] = []
    cursor = config.window_start
    while cursor + step <= config.window_end:
        slots.append(
            EntrySlot(
                config_id=config.id,
                event_id=config.event_id,
                starts_at=cursor,
                ends_at=cursor + step,
                capacity=config.capacity_per_slot,
            )
        )
        cursor += step
    if not slots:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Window is shorter than one slot",
        )
    db.add_all(slots)
    return slots


def _eligible_attendee_ids(db: Session, event_id: int) -> list[int]:
    """Return unassigned eligible attendee IDs for the event in deterministic order.

    Uses valid tickets ordered by purchase order (Ticket.id). When an event has no
    tickets issued yet, falls back to confirmed session registrations so organizers
    can still allocate slots before ticketing checkout is enabled.
    """
    assigned_subq = select(EntrySlotAssignment.attendee_id).where(
        EntrySlotAssignment.event_id == event_id
    )
    has_any_tickets = db.scalar(
        select(Ticket.id).where(Ticket.event_id == event_id).limit(1)
    )
    if has_any_tickets is not None:
        rows = db.scalars(
            select(Ticket.attendee_id)
            .where(
                Ticket.event_id == event_id,
                Ticket.status == TicketStatus.VALID,
                Ticket.attendee_id.not_in(assigned_subq),
            )
            .order_by(Ticket.id)
        ).all()
    else:
        rows = db.scalars(
            select(SessionRegistration.attendee_id)
            .join(EventSession, EventSession.id == SessionRegistration.session_id)
            .where(
                EventSession.event_id == event_id,
                SessionRegistration.status == "confirmed",
                SessionRegistration.attendee_id.not_in(assigned_subq),
            )
            .order_by(SessionRegistration.id)
        ).all()
    # Deduplicate while preserving order (one assignment per event per attendee).
    return list(dict.fromkeys(rows))


def allocate_slots(db: Session, event_id: int, config_id: int | None = None) -> dict:
    """Assign every unassigned eligible attendee to the earliest slot with space.

    Safe to re-run: attendees who already hold an assignment for the event are
    skipped and no slot exceeds its capacity.
    """
    slot_query = select(EntrySlot).where(EntrySlot.event_id == event_id)
    if config_id is not None:
        slot_query = slot_query.where(EntrySlot.config_id == config_id)
    slots = list(
        db.scalars(slot_query.order_by(EntrySlot.starts_at, EntrySlot.id).with_for_update()).all()
    )

    queue = _eligible_attendee_ids(db, event_id)
    assigned = 0
    for slot in slots:
        while queue and slot.assigned_count < slot.capacity:
            attendee_id = queue.pop(0)
            db.add(
                EntrySlotAssignment(
                    event_id=event_id,
                    slot_id=slot.id,
                    attendee_id=attendee_id,
                )
            )
            slot.assigned_count += 1
            assigned += 1
    db.commit()
    return {
        "assigned": assigned,
        "unassigned": len(queue),
        "total_capacity": sum(s.capacity for s in slots),
        "note": "Increase capacity per slot or extend the window." if queue else None,
    }


def get_assignment(db: Session, event_id: int, attendee_id: int) -> EntrySlotAssignment:
    row = db.scalar(
        select(EntrySlotAssignment).where(
            EntrySlotAssignment.event_id == event_id,
            EntrySlotAssignment.attendee_id == attendee_id,
        )
    )
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No entry slot assigned yet")
    return row


def list_alternatives(db: Session, assignment: EntrySlotAssignment) -> list[EntrySlot]:
    now = datetime.now(UTC)
    return list(
        db.scalars(
            select(EntrySlot)
            .where(
                EntrySlot.event_id == assignment.event_id,
                EntrySlot.id != assignment.slot_id,
                EntrySlot.assigned_count < EntrySlot.capacity,
                EntrySlot.starts_at > now,
            )
            .order_by(EntrySlot.starts_at, EntrySlot.id)
        ).all()
    )


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def change_slot(
    db: Session,
    assignment: EntrySlotAssignment,
    new_slot_id: int,
) -> EntrySlotAssignment:
    """Move an attendee to another slot if it has not started and still has room.

    Uses a single conditional UPDATE so concurrent requests racing for the last
    seat cannot overbook the target slot.
    """
    now = datetime.now(UTC)
    old_slot = db.get(EntrySlot, assignment.slot_id)
    new_slot = db.get(EntrySlot, new_slot_id)
    if not new_slot or new_slot.event_id != assignment.event_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Slot not found for this event")
    if old_slot and new_slot.id == old_slot.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already in this slot")
    if old_slot and _as_utc(old_slot.starts_at) <= now:
        raise HTTPException(status.HTTP_409_CONFLICT, "Your current slot has already started")
    if _as_utc(new_slot.starts_at) <= now:
        raise HTTPException(status.HTTP_409_CONFLICT, "That slot has already started")

    claimed = db.execute(
        update(EntrySlot)
        .where(EntrySlot.id == new_slot.id, EntrySlot.assigned_count < EntrySlot.capacity)
        .values(assigned_count=EntrySlot.assigned_count + 1)
    )
    if claimed.rowcount == 0:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "That slot is full")

    if old_slot:
        db.execute(
            update(EntrySlot)
            .where(EntrySlot.id == old_slot.id, EntrySlot.assigned_count > 0)
            .values(assigned_count=EntrySlot.assigned_count - 1)
        )
    assignment.slot_id = new_slot.id
    assignment.changed_by_request = True
    db.commit()
    db.refresh(assignment)
    return assignment
