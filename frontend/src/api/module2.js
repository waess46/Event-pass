// Module 2 - Smart Crowd & Venue Navigation API helpers (Feature 6: Entry Slots).
import { api } from "./client.js";

export const entrySlotsApi = {
  // Organizer endpoints
  listForEvent: (eventId) => api(`/api/organizer/events/${eventId}/entry-slots`),
  createConfig: (eventId, body) =>
    api(`/api/organizer/events/${eventId}/entry-slots/configs`, { method: "POST", body }),
  allocate: (eventId, configId) => {
    const query = configId ? `?config_id=${encodeURIComponent(configId)}` : "";
    return api(`/api/organizer/events/${eventId}/entry-slots/allocate${query}`, { method: "POST" });
  },

  // Attendee endpoints
  mySlot: (eventId) => api(`/api/events/${eventId}/entry-slots/my-slot`),
  alternatives: (eventId) => api(`/api/events/${eventId}/entry-slots/alternatives`),
  changeSlot: (eventId, slotId) =>
    api(`/api/events/${eventId}/entry-slots/change`, { method: "POST", body: { slot_id: slotId } }),
};
