"""Module 2 / Feature 6 - Queue-Aware Entry Slot Allocator routes.

Organizer endpoints (events:manage + event ownership):
  * POST /api/organizer/events/{event_id}/entry-slots/configs
  * GET  /api/organizer/events/{event_id}/entry-slots
  * POST /api/organizer/events/{event_id}/entry-slots/allocate

Attendee endpoints (authenticated user):
  * GET  /api/events/{event_id}/entry-slots/my-slot
  * GET  /api/events/{event_id}/entry-slots/alternatives
  * POST /api/events/{event_id}/entry-slots/change
"""
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSessionT

from app.api.deps import CurrentUser, DbSession, require_permission
from app.api.routes.organizer import owned_event
from app.models import EntrySlot, EntrySlotConfig, Event, User, VenueNode
from app.services import audit
from app.services import entry_slots as svc

router = APIRouter(prefix="/api", tags=["Feature 6 - Entry Slots"])

Manager = Annotated[User, Depends(require_permission("events:manage"))]


# ---------- schemas ----------
class EntrySlotConfigBody(BaseModel):
    entrance_name: str | None = Field(default="Main Gate", max_length=80)
    entrance_node_id: int | None = None
    window_start: datetime
    window_end: datetime
    slot_minutes: int = Field(ge=5, le=240)
    capacity_per_slot: int = Field(gt=0, le=10_000)

    @model_validator(mode="after")
    def check_window(self):
        if self.window_start.tzinfo is None or self.window_end.tzinfo is None:
            raise ValueError("Dates must include a time zone, e.g. 2026-12-20T10:00:00+06:00")
        if self.window_end <= self.window_start:
            raise ValueError("window_end must be after window_start")
        return self


class ChangeSlotBody(BaseModel):
    slot_id: int


# ---------- helpers ----------
def _entrance_names(db: DbSessionT, configs: list[EntrySlotConfig]) -> dict[int, str]:
    node_ids = [c.entrance_node_id for c in configs if c.entrance_node_id is not None]
    if not node_ids:
        return {}
    nodes = db.scalars(select(VenueNode).where(VenueNode.id.in_(node_ids))).all()
    return {n.id: n.name for n in nodes}


def _slot_out(slot: EntrySlot, entrance_name: str | None = None) -> dict:
    return {
        "id": slot.id,
        "config_id": slot.config_id,
        "event_id": slot.event_id,
        "entrance_name": entrance_name or "Main Entrance",
        "starts_at": slot.starts_at,
        "ends_at": slot.ends_at,
        "capacity": slot.capacity,
        "assigned_count": slot.assigned_count,
        "remaining": max(0, slot.capacity - slot.assigned_count),
    }


def _config_out(
    cfg: EntrySlotConfig,
    slots: list[EntrySlot],
    names_by_node: dict[int, str],
) -> dict:
    entrance_name = (
        names_by_node.get(cfg.entrance_node_id, "Main Entrance")
        if cfg.entrance_node_id
        else "Main Entrance"
    )
    return {
        "id": cfg.id,
        "event_id": cfg.event_id,
        "entrance_node_id": cfg.entrance_node_id,
        "entrance_name": entrance_name,
        "window_start": cfg.window_start,
        "window_end": cfg.window_end,
        "slot_minutes": cfg.slot_minutes,
        "capacity_per_slot": cfg.capacity_per_slot,
        "slots": [_slot_out(s, entrance_name) for s in slots],
    }


# ---------- organizer endpoints ----------
@router.post("/organizer/events/{event_id}/entry-slots/configs", status_code=status.HTTP_201_CREATED)
def create_slot_config(event_id: int, body: EntrySlotConfigBody, db: DbSession, user: Manager):
    event = owned_event(db, event_id, user, write=True)

    entrance_node_id = body.entrance_node_id
    if entrance_node_id is not None:
        node = db.get(VenueNode, entrance_node_id)
        if not node or node.event_id != event.id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Entrance node does not belong to this event")
    elif body.entrance_name:
        node = svc.get_or_create_entrance_node(db, event.id, body.entrance_name)
        entrance_node_id = node.id if node else None

    cfg = EntrySlotConfig(
        event_id=event.id,
        entrance_node_id=entrance_node_id,
        window_start=body.window_start,
        window_end=body.window_end,
        slot_minutes=body.slot_minutes,
        capacity_per_slot=body.capacity_per_slot,
    )
    db.add(cfg)
    db.flush()
    slots = svc.generate_slots(db, cfg)
    audit.record(
        db,
        user.id,
        "entry_slots.config_create",
        "event",
        event.id,
        config_id=cfg.id,
        slot_count=len(slots),
    )
    db.commit()
    names = _entrance_names(db, [cfg])
    return _config_out(cfg, slots, names)


@router.get("/organizer/events/{event_id}/entry-slots")
def list_event_entry_slots(event_id: int, db: DbSession, user: Manager):
    event = owned_event(db, event_id, user)
    configs = list(
        db.scalars(
            select(EntrySlotConfig)
            .where(EntrySlotConfig.event_id == event.id)
            .order_by(EntrySlotConfig.window_start, EntrySlotConfig.id)
        ).all()
    )
    slots = list(
        db.scalars(
            select(EntrySlot)
            .where(EntrySlot.event_id == event.id)
            .order_by(EntrySlot.starts_at, EntrySlot.id)
        ).all()
    )
    by_config: dict[int, list[EntrySlot]] = {}
    for s in slots:
        by_config.setdefault(s.config_id, []).append(s)
    names = _entrance_names(db, configs)
    return {
        "event_id": event.id,
        "timezone": event.timezone,
        "configs": [_config_out(c, by_config.get(c.id, []), names) for c in configs],
    }


@router.post("/organizer/events/{event_id}/entry-slots/allocate")
def allocate_event_slots(
    event_id: int,
    db: DbSession,
    user: Manager,
    config_id: int | None = Query(default=None),
):
    event = owned_event(db, event_id, user, write=True)
    if config_id is not None:
        cfg = db.get(EntrySlotConfig, config_id)
        if not cfg or cfg.event_id != event.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry slot config not found for this event")
    result = svc.allocate_slots(db, event.id, config_id=config_id)
    audit.record(
        db,
        user.id,
        "entry_slots.allocate",
        "event",
        event.id,
        config_id=config_id,
        assigned=result["assigned"],
        unassigned=result["unassigned"],
    )
    db.commit()
    return result


# ---------- attendee endpoints ----------
def _slot_entrance_name(db: DbSessionT, slot: EntrySlot) -> str:
    cfg = db.get(EntrySlotConfig, slot.config_id)
    if cfg and cfg.entrance_node_id:
        node = db.get(VenueNode, cfg.entrance_node_id)
        if node:
            return node.name
    return "Main Entrance"


@router.get("/events/{event_id}/entry-slots/my-slot")
def my_entry_slot(event_id: int, db: DbSession, user: CurrentUser):
    if not db.get(Event, event_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    assignment = svc.get_assignment(db, event_id, user.id)
    slot = db.get(EntrySlot, assignment.slot_id)
    if not slot:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Assigned slot not found")
    entrance_name = _slot_entrance_name(db, slot)
    return {
        "event_id": event_id,
        "entrance_name": entrance_name,
        "slot": _slot_out(slot, entrance_name),
        "changed_by_request": assignment.changed_by_request,
    }


@router.get("/events/{event_id}/entry-slots/alternatives")
def my_slot_alternatives(event_id: int, db: DbSession, user: CurrentUser):
    if not db.get(Event, event_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    assignment = svc.get_assignment(db, event_id, user.id)
    alts = svc.list_alternatives(db, assignment)
    config_ids = {s.config_id for s in alts}
    configs = (
        list(db.scalars(select(EntrySlotConfig).where(EntrySlotConfig.id.in_(config_ids))).all())
        if config_ids
        else []
    )
    names = _entrance_names(db, configs)
    cfg_name = {
        c.id: names.get(c.entrance_node_id, "Main Entrance") if c.entrance_node_id else "Main Entrance"
        for c in configs
    }
    return [_slot_out(s, cfg_name.get(s.config_id, "Main Entrance")) for s in alts]


@router.post("/events/{event_id}/entry-slots/change")
def change_my_slot(event_id: int, body: ChangeSlotBody, db: DbSession, user: CurrentUser):
    if not db.get(Event, event_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    assignment = svc.get_assignment(db, event_id, user.id)
    updated = svc.change_slot(db, assignment, body.slot_id)
    slot = db.get(EntrySlot, updated.slot_id)
    entrance_name = _slot_entrance_name(db, slot)
    return {
        "event_id": event_id,
        "entrance_name": entrance_name,
        "slot": _slot_out(slot, entrance_name),
        "changed_by_request": updated.changed_by_request,
    }
