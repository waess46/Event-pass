"""Tests for Module 2 / Feature 6: Queue-Aware Entry Slot Allocator."""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.models import Booking, EntrySlot, Ticket, TicketCategory
from app.models.enums import BookingStatus, Role, TicketStatus
from tests.conftest import auth, make_user


def _issue_tickets(db, event_id: int, count: int) -> list:
    cat = TicketCategory(
        event_id=event_id,
        name=f"General-{uuid.uuid4().hex[:6]}",
        price=Decimal("0"),
        quantity=max(count, 10),
        sold=count,
    )
    db.add(cat)
    db.flush()

    attendees = []
    for _ in range(count):
        att = make_user(db, Role.ATTENDEE)
        booking = Booking(
            attendee_id=att.id,
            event_id=event_id,
            ticket_category_id=cat.id,
            quantity=1,
            total_amount=Decimal("0"),
            status=BookingStatus.PAID,
        )
        db.add(booking)
        db.flush()
        db.add(
            Ticket(
                booking_id=booking.id,
                attendee_id=att.id,
                event_id=event_id,
                code=f"TKT-{uuid.uuid4().hex[:12]}",
                status=TicketStatus.VALID,
            )
        )
        attendees.append(att)
    db.commit()
    return attendees


def _create_config(
    client,
    organizer,
    event_id: int,
    *,
    cap: int = 2,
    minutes: int = 15,
    hours: int = 1,
    start_in: int = 2,
):
    start = datetime.now(UTC) + timedelta(hours=start_in)
    r = client.post(
        f"/api/organizer/events/{event_id}/entry-slots/configs",
        headers=auth(organizer),
        json={
            "entrance_name": "Main Gate",
            "capacity_per_slot": cap,
            "slot_minutes": minutes,
            "window_start": start.isoformat(),
            "window_end": (start + timedelta(hours=hours)).isoformat(),
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_slots_generated(client, published_event):
    org, event = published_event["organizer"], published_event["event"]
    cfg = _create_config(client, org, event.id, cap=2, minutes=15, hours=1)
    assert cfg["entrance_name"] == "Main Gate"
    assert len(cfg["slots"]) == 4
    assert all(s["capacity"] == 2 and s["remaining"] == 2 for s in cfg["slots"])

    listed = client.get(f"/api/organizer/events/{event.id}/entry-slots", headers=auth(org))
    assert listed.status_code == 200
    assert len(listed.json()["configs"]) == 1
    assert len(listed.json()["configs"][0]["slots"]) == 4


def test_only_organizer_can_manage(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    attendee = make_user(db, Role.ATTENDEE)
    start = datetime.now(UTC) + timedelta(hours=2)
    r = client.post(
        f"/api/organizer/events/{event.id}/entry-slots/configs",
        headers=auth(attendee),
        json={
            "entrance_name": "Gate B",
            "capacity_per_slot": 1,
            "slot_minutes": 10,
            "window_start": start.isoformat(),
            "window_end": (start + timedelta(hours=1)).isoformat(),
        },
    )
    assert r.status_code == 403

    _create_config(client, org, event.id)
    r_alloc = client.post(
        f"/api/organizer/events/{event.id}/entry-slots/allocate",
        headers=auth(attendee),
    )
    assert r_alloc.status_code == 403


def test_allocate_fills_in_order_and_respects_capacity(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    _issue_tickets(db, event.id, 6)
    _create_config(client, org, event.id, cap=2, minutes=15, hours=1)  # 4 slots x 2 = 8 seats

    res = client.post(f"/api/organizer/events/{event.id}/entry-slots/allocate", headers=auth(org)).json()
    assert res["assigned"] == 6
    assert res["unassigned"] == 0

    slots = client.get(f"/api/organizer/events/{event.id}/entry-slots", headers=auth(org)).json()["configs"][0]["slots"]
    assert [s["assigned_count"] for s in slots] == [2, 2, 2, 0]

    # Re-running allocation is idempotent
    res2 = client.post(f"/api/organizer/events/{event.id}/entry-slots/allocate", headers=auth(org)).json()
    assert res2["assigned"] == 0
    assert res2["unassigned"] == 0


def test_overflow_reported_not_overbooked(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    _issue_tickets(db, event.id, 6)
    _create_config(client, org, event.id, cap=1, minutes=30, hours=1)  # 2 seats, 6 tickets

    res = client.post(f"/api/organizer/events/{event.id}/entry-slots/allocate", headers=auth(org)).json()
    assert res["assigned"] == 2
    assert res["unassigned"] == 4
    assert res["note"]


def test_attendee_sees_slot_and_alternatives(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    attendees = _issue_tickets(db, event.id, 6)
    _create_config(client, org, event.id, cap=2, minutes=15, hours=1)
    client.post(f"/api/organizer/events/{event.id}/entry-slots/allocate", headers=auth(org))

    mine = client.get(f"/api/events/{event.id}/entry-slots/my-slot", headers=auth(attendees[0])).json()
    assert mine["entrance_name"] == "Main Gate"
    assert mine["changed_by_request"] is False

    alts = client.get(f"/api/events/{event.id}/entry-slots/alternatives", headers=auth(attendees[0])).json()
    assert mine["slot"]["id"] not in [a["id"] for a in alts]
    assert len(alts) == 1
    assert all(a["remaining"] > 0 for a in alts)


def test_change_slot_moves_counts(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    attendees = _issue_tickets(db, event.id, 6)
    _create_config(client, org, event.id, cap=2, minutes=15, hours=1)
    client.post(f"/api/organizer/events/{event.id}/entry-slots/allocate", headers=auth(org))

    old_id = client.get(f"/api/events/{event.id}/entry-slots/my-slot", headers=auth(attendees[0])).json()["slot"]["id"]
    target_id = client.get(
        f"/api/events/{event.id}/entry-slots/alternatives", headers=auth(attendees[0])
    ).json()[-1]["id"]

    r = client.post(
        f"/api/events/{event.id}/entry-slots/change",
        headers=auth(attendees[0]),
        json={"slot_id": target_id},
    )
    assert r.status_code == 200
    assert r.json()["changed_by_request"] is True
    assert r.json()["slot"]["id"] == target_id

    slots = client.get(f"/api/organizer/events/{event.id}/entry-slots", headers=auth(org)).json()["configs"][0]["slots"]
    by_id = {s["id"]: s for s in slots}
    assert by_id[old_id]["assigned_count"] == 1
    assert by_id[target_id]["assigned_count"] == 1


def test_cannot_change_into_full_slot(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    attendees = _issue_tickets(db, event.id, 6)
    _create_config(client, org, event.id, cap=2, minutes=15, hours=1)
    client.post(f"/api/organizer/events/{event.id}/entry-slots/allocate", headers=auth(org))

    mine_id = client.get(f"/api/events/{event.id}/entry-slots/my-slot", headers=auth(attendees[0])).json()["slot"]["id"]
    other_full = (
        db.query(EntrySlot)
        .filter(
            EntrySlot.event_id == event.id,
            EntrySlot.id != mine_id,
            EntrySlot.assigned_count >= EntrySlot.capacity,
        )
        .first()
    )
    r = client.post(
        f"/api/events/{event.id}/entry-slots/change",
        headers=auth(attendees[0]),
        json={"slot_id": other_full.id},
    )
    assert r.status_code == 409
    assert "full" in r.json()["detail"].lower()


def test_cannot_change_after_slot_started(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    attendees = _issue_tickets(db, event.id, 6)
    _create_config(client, org, event.id, cap=2, minutes=15, hours=1)
    client.post(f"/api/organizer/events/{event.id}/entry-slots/allocate", headers=auth(org))

    mine_id = client.get(f"/api/events/{event.id}/entry-slots/my-slot", headers=auth(attendees[0])).json()["slot"]["id"]
    slot = db.get(EntrySlot, mine_id)
    slot.starts_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()

    target_id = client.get(
        f"/api/events/{event.id}/entry-slots/alternatives", headers=auth(attendees[0])
    ).json()[0]["id"]
    r = client.post(
        f"/api/events/{event.id}/entry-slots/change",
        headers=auth(attendees[0]),
        json={"slot_id": target_id},
    )
    assert r.status_code == 409


def test_no_assignment_yet(client, db, published_event):
    org, event = published_event["organizer"], published_event["event"]
    attendee = make_user(db, Role.ATTENDEE)
    _create_config(client, org, event.id)
    r = client.get(f"/api/events/{event.id}/entry-slots/my-slot", headers=auth(attendee))
    assert r.status_code == 404


def test_invalid_window_rejected(client, published_event):
    org, event = published_event["organizer"], published_event["event"]
    start = datetime.now(UTC) + timedelta(hours=2)
    r = client.post(
        f"/api/organizer/events/{event.id}/entry-slots/configs",
        headers=auth(org),
        json={
            "entrance_name": "Main Gate",
            "capacity_per_slot": 10,
            "slot_minutes": 30,
            "window_start": start.isoformat(),
            "window_end": (start + timedelta(minutes=15)).isoformat(),
        },
    )
    assert r.status_code == 422
