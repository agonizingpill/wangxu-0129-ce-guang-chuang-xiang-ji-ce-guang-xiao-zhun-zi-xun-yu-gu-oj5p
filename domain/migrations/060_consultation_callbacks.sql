-- The handover callback list and the mature-window funnel read every event of
-- an entry across all of its revisions: a shift change republishes the entry
-- (new duty signature) while phone number and served camera bodies stay the
-- same, so consultation numbers must not be pinned to a single revision.
CREATE INDEX consultation_events_entry_trace ON consultation_events (entry, trace, at, event);
