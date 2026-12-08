// Module 2 / Feature 6 - Organizer Queue-Aware Entry Slot Allocator page.
import { useCallback, useEffect, useState } from "react";
import { organizerApi } from "../../api/endpoints.js";
import { entrySlotsApi } from "../../api/module2.js";
import { Button, Card, ErrorBox, Field, Spinner, inputCls } from "../../components/ui.jsx";
import { formatInZone, fromZonedInput } from "../../utils/time.js";

function fmtTime(iso, timeZone = "Asia/Dhaka") {
  return new Date(iso).toLocaleTimeString([], { timeZone, hour: "2-digit", minute: "2-digit" });
}

export default function OrganizerEntrySlots() {
  const [events, setEvents] = useState([]);
  const [eventId, setEventId] = useState("");
  const [slotData, setSlotData] = useState(null);
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  const [form, setForm] = useState({
    entrance_name: "Main Gate",
    capacity_per_slot: 100,
    slot_minutes: 15,
    window_start: "",
    window_end: "",
  });

  useEffect(() => {
    organizerApi
      .events()
      .then((list) => {
        setEvents(list);
        if (list.length > 0) setEventId(String(list[0].id));
      })
      .catch((e) => setErr(e.message))
      .finally(() => setLoading(false));
  }, []);

  const selectedEvent = events.find((e) => String(e.id) === String(eventId));
  const tz = slotData?.timezone || selectedEvent?.timezone || "Asia/Dhaka";

  const loadSlots = useCallback(async () => {
    if (!eventId) return;
    try {
      setSlotData(await entrySlotsApi.listForEvent(eventId));
      setErr("");
    } catch (e) {
      setErr(e.message);
    }
  }, [eventId]);

  useEffect(() => {
    setResult(null);
    loadSlots();
  }, [loadSlots]);

  async function handleCreate(e) {
    e.preventDefault();
    if (!eventId) return;
    setSaving(true);
    setErr("");
    try {
      await entrySlotsApi.createConfig(eventId, {
        entrance_name: form.entrance_name,
        capacity_per_slot: Number(form.capacity_per_slot),
        slot_minutes: Number(form.slot_minutes),
        window_start: fromZonedInput(form.window_start, tz),
        window_end: fromZonedInput(form.window_end, tz),
      });
      await loadSlots();
    } catch (e2) {
      setErr(e2.message);
    } finally {
      setSaving(false);
    }
  }

  async function handleAllocate(configId) {
    setSaving(true);
    setErr("");
    try {
      setResult(await entrySlotsApi.allocate(eventId, configId));
      await loadSlots();
    } catch (e2) {
      setErr(e2.message);
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <Spinner label="Loading your events..." />;

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-ink">Entry Slots</h1>
          <p className="text-sm text-muted">Configure entrance windows and allocate attendees without overbooking.</p>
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

      {events.length === 0 ? (
        <Card>
          <p className="text-sm text-muted">Create an event first to configure entry slots.</p>
        </Card>
      ) : (
        <>
          <Card>
            <form onSubmit={handleCreate} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <h2 className="text-lg font-semibold sm:col-span-2">Add an entrance window</h2>
              <Field label="Entrance name">
                <input
                  className={inputCls}
                  value={form.entrance_name}
                  onChange={(e) => setForm({ ...form, entrance_name: e.target.value })}
                  required
                />
              </Field>
              <Field label="Capacity per slot">
                <input
                  className={inputCls}
                  type="number"
                  min="1"
                  value={form.capacity_per_slot}
                  onChange={(e) => setForm({ ...form, capacity_per_slot: e.target.value })}
                  required
                />
              </Field>
              <Field label="Slot length (minutes)">
                <input
                  className={inputCls}
                  type="number"
                  min="5"
                  max="240"
                  value={form.slot_minutes}
                  onChange={(e) => setForm({ ...form, slot_minutes: e.target.value })}
                  required
                />
              </Field>
              <div className="flex items-end text-xs text-muted">Times use event zone ({tz})</div>
              <Field label="Window opens">
                <input
                  className={inputCls}
                  type="datetime-local"
                  value={form.window_start}
                  onChange={(e) => setForm({ ...form, window_start: e.target.value })}
                  required
                />
              </Field>
              <Field label="Window closes">
                <input
                  className={inputCls}
                  type="datetime-local"
                  value={form.window_end}
                  onChange={(e) => setForm({ ...form, window_end: e.target.value })}
                  required
                />
              </Field>
              <div className="sm:col-span-2">
                <Button type="submit" disabled={saving}>
                  {saving ? "Saving..." : "Create slots"}
                </Button>
              </div>
            </form>
          </Card>

          {result && (
            <div className="rounded-lg border border-line bg-surface p-3 text-sm">
              Assigned <strong>{result.assigned}</strong> attendees.{" "}
              {result.unassigned > 0 && (
                <span className="font-semibold text-danger">
                  {result.unassigned} still without a slot. {result.note}
                </span>
              )}
            </div>
          )}

          {(slotData?.configs || []).map((cfg) => (
            <Card key={cfg.id} className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-semibold text-ink">
                    {cfg.entrance_name}{" "}
                    <span className="text-sm font-normal text-muted">
                      ({cfg.capacity_per_slot} per {cfg.slot_minutes} min)
                    </span>
                  </h3>
                  <p className="text-xs text-muted">
                    {formatInZone(cfg.window_start, tz)} – {fmtTime(cfg.window_end, tz)}
                  </p>
                </div>
                <Button variant="secondary" disabled={saving} onClick={() => handleAllocate(cfg.id)}>
                  Assign attendees
                </Button>
              </div>
              <div className="space-y-1.5">
                {cfg.slots.map((s) => (
                  <div key={s.id} className="flex items-center gap-3 text-sm">
                    <span className="w-32 text-muted">
                      {fmtTime(s.starts_at, tz)} – {fmtTime(s.ends_at, tz)}
                    </span>
                    <div className="h-3 flex-1 overflow-hidden rounded bg-line/40">
                      <div
                        className="h-full bg-brand"
                        style={{ width: `${Math.min(100, (s.assigned_count / s.capacity) * 100)}%` }}
                      />
                    </div>
                    <span className="w-16 text-right tabular-nums">
                      {s.assigned_count}/{s.capacity}
                    </span>
                  </div>
                ))}
              </div>
            </Card>
          ))}
        </>
      )}
    </div>
  );
}
