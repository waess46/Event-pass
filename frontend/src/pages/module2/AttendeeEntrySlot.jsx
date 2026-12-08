// Module 2 / Feature 6 - Attendee Entry Slot viewer and switcher.
import { useCallback, useEffect, useState } from "react";
import { eventsApi } from "../../api/endpoints.js";
import { entrySlotsApi } from "../../api/module2.js";
import { Button, Card, ErrorBox, Spinner, inputCls } from "../../components/ui.jsx";
import { formatInZone } from "../../utils/time.js";

function fmtEnd(iso, timeZone = "Asia/Dhaka") {
  return new Date(iso).toLocaleTimeString([], { timeZone, hour: "2-digit", minute: "2-digit" });
}

export default function AttendeeEntrySlot() {
  const [events, setEvents] = useState([]);
  const [eventId, setEventId] = useState("");
  const [mine, setMine] = useState(null);
  const [alts, setAlts] = useState([]);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");

  useEffect(() => {
    eventsApi
      .list()
      .then((list) => {
        setEvents(list);
        if (list.length > 0) setEventId(String(list[0].id));
      })
      .catch((e) => setErr(e.message))
      .finally(() => setLoading(false));
  }, []);

  const selectedEvent = events.find((e) => String(e.id) === String(eventId));
  const tz = selectedEvent?.timezone || "Asia/Dhaka";

  const loadMine = useCallback(async () => {
    if (!eventId) return;
    setOpen(false);
    try {
      setMine(await entrySlotsApi.mySlot(eventId));
      setErr("");
    } catch (e) {
      setMine(null);
      setErr(e.message);
    }
  }, [eventId]);

  useEffect(() => {
    loadMine();
  }, [loadMine]);

  async function showAlts() {
    try {
      setAlts(await entrySlotsApi.alternatives(eventId));
      setOpen(true);
      setErr("");
    } catch (e) {
      setErr(e.message);
    }
  }

  async function pick(slotId) {
    try {
      setMine(await entrySlotsApi.changeSlot(eventId, slotId));
      setOpen(false);
      setErr("");
    } catch (e) {
      setErr(e.message);
      try {
        setAlts(await entrySlotsApi.alternatives(eventId));
      } catch {
        // ignore follow-up refresh error
      }
    }
  }

  if (loading) return <Spinner label="Loading events..." />;

  return (
    <div className="mx-auto max-w-lg space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-ink">My Entry Slot</h1>
          <p className="text-sm text-muted">Arrive during your assigned window to skip the main queue.</p>
        </div>
        {events.length > 0 && (
          <select
            className={inputCls}
            value={eventId}
            onChange={(e) => setEventId(e.target.value)}
            aria-label="Select event"
          >
            {events.map((ev) => (
              <option key={ev.id} value={ev.id}>
                {ev.title}
              </option>
            ))}
          </select>
        )}
      </div>

      {err && <ErrorBox message={err} />}

      {!mine ? (
        <Card>
          <p className="text-sm text-muted">
            {events.length === 0 ? "No published events found." : "No entry slot assigned for this event yet."}
          </p>
        </Card>
      ) : (
        <Card className="space-y-3">
          <div className="text-sm text-muted">{mine.entrance_name}</div>
          <div className="text-2xl font-semibold text-ink">
            {formatInZone(mine.slot.starts_at, tz)} – {fmtEnd(mine.slot.ends_at, tz)}
          </div>
          <p className="text-sm text-muted">Arrive within this window to skip the main queue.</p>
          {!open ? (
            <Button variant="secondary" onClick={showAlts}>
              Request a different slot
            </Button>
          ) : (
            <div className="space-y-2">
              {alts.length === 0 && <p className="text-sm text-muted">No other slots have space right now.</p>}
              {alts.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => pick(s.id)}
                  className="flex w-full justify-between rounded-lg border border-line px-3 py-2 text-sm hover:bg-surface"
                >
                  <span>
                    {s.entrance_name} · {formatInZone(s.starts_at, tz)}
                  </span>
                  <span className="text-muted">{s.remaining} left</span>
                </button>
              ))}
              <button type="button" onClick={() => setOpen(false)} className="text-sm text-muted underline">
                Cancel
              </button>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
