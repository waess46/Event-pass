// Module 2 - Smart Crowd & Venue Navigation (Features 5-8). Owned by Member 2.
// Organizer pages go under "organizer/...", gate staff pages under "staff/...". Use nav order 50-79.
import ComingSoon from "../pages/ComingSoon.jsx";
import AttendeeEntrySlot from "../pages/module2/AttendeeEntrySlot.jsx";
import OrganizerEntrySlots from "../pages/module2/OrganizerEntrySlots.jsx";

export default [
  {
    path: "entry-slots",
    roles: ["attendee"],
    nav: { label: "Entry Slots", order: 55 },
    element: <AttendeeEntrySlot />,
  },
  {
    path: "organizer/entry-slots",
    roles: ["organizer"],
    nav: { label: "Entry Slots", order: 55 },
    element: <OrganizerEntrySlots />,
  },
  {
    path: "venue-map",
    roles: ["attendee"],
    nav: { label: "Venue Map", order: 60 },
    element: (
      <ComingSoon
        title="Venue Map"
        feature="Feature 7"
        description="Find the shortest route between rooms on the venue map."
      />
    ),
  },
];
