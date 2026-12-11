"""Record camera-meter consultation events and serve mature-window conversion estimates."""
from dataclasses import dataclass
from datetime import datetime
from hashlib import blake2b
from math import sqrt

from domain import calibrations, cameras, forecasts, repair_shops, touchpoints
from domain.contract import require_int, require_text
from runtime.errors import BusinessError

EVENT_TYPES = {'impression', 'click', 'reservation'}
# Two overlapping handover shifts share one callback list; keep their labels stable.
EARLY_SHIFT = 'early'
LATE_SHIFT = 'night'


def instant(raw):
    try:
        stamp = datetime.fromisoformat(raw)
        if stamp.utcoffset() is None:
            return None
        return int(stamp.timestamp())
    except (ValueError, OSError, OverflowError):
        return None


def intake(conn, body, role):
    event = require_text(body, 'event', limit=80)
    kind = require_text(body, 'kind', limit=30)
    event_time = instant(require_text(body, 'at', limit=30))
    touchpoint = require_text(body, 'touchpoint', limit=80)
    trace = require_text(body, 'trace', limit=80)
    if kind not in EVENT_TYPES or event_time is None:
        raise BusinessError('Event type and explicit timezone timestamp are required', 400, code='invalid_event')
    registration = touchpoints.read_live(conn, touchpoint)
    if registration is None or not registration['enabled']:
        raise BusinessError('Consultation entry is disabled', code='stale_reference')
    item = (event, trace, kind, event_time, touchpoint, registration['revision'])
    prior = conn.execute('SELECT * FROM consultation_events WHERE event=?', (event,)).fetchone()
    if prior and tuple(prior) != item:
        raise BusinessError('Event key cannot be reassigned', code='event_conflict')
    conn.execute('INSERT OR IGNORE INTO consultation_events VALUES(?,?,?,?,?,?)', item)
    return {'event': event, 'status': 'duplicate' if prior else 'recorded', 'kind': kind, 'source_revision': registration['revision']}


def load_journeys(conn, entry, now):
    """Group every event ever logged against an entry by trace.

    A shift handover may republish the entry under a new revision (the duty
    signature changes) while the phone number and served camera bodies stay the
    same. Consultation numbers therefore belong to the entry, not to one of its
    revisions, so the funnel and callback list read across every revision.
    """
    records = conn.execute(
        'SELECT trace,kind,at FROM consultation_events WHERE entry=? AND at<=? ORDER BY trace,at,event',
        (entry, now),
    )
    journeys = {}
    for row in records:
        journey = journeys.setdefault(row['trace'], {event: [] for event in EVENT_TYPES})
        journey[row['kind']].append(row['at'])
    return journeys


def assign_shift(trace):
    """Pin one consultation number to exactly one handover shift.

    The digest is derived from the consultation number itself, so both shifts
    compute the same owner and repeated reads always agree.
    """
    digest = blake2b(trace.encode('utf-8'), digest_size=8).digest()
    return EARLY_SHIFT if int.from_bytes(digest, 'big') % 2 == 0 else LATE_SHIFT


@dataclass(frozen=True)
class Rates:
    shown: int
    clicked: int
    booked: int
    pending: int


def rates(conn, source, now, window):
    journeys = load_journeys(conn, source, now)
    completed = clicks = reservations = pending = 0
    for stage in journeys.values():
        if not stage['impression']:
            continue
        started = stage['impression'][0]
        boundary = started + window
        if boundary > now:
            pending += 1
            continue
        completed += 1
        valid_clicks = [time for time in stage['click'] if started <= time <= boundary]
        if not valid_clicks:
            continue
        clicks += 1
        reservations += int(any(valid_clicks[0] <= time <= boundary for time in stage['reservation']))
    return Rates(completed, clicks, reservations, pending)


def estimate(conn, body, role):
    ref = require_text(body, 'forecast', limit=80)
    as_of = instant(require_text(body, 'as_of', limit=30))
    window_hours = require_int(body, 'window_hours', 1, 168, default=24)
    if as_of is None:
        return {'status': 'needs_review', 'reason': 'invalid_as_of'}
    policy = forecasts.read_live(conn, ref)
    if policy is None:
        return {'status': 'unavailable', 'reason': 'forecast_policy_inactive'}
    point = touchpoints.read_live(conn, policy['touchpoints_ref'])
    calibration = calibrations.read_live(conn, point['calibrations_ref'])
    camera = cameras.read_live(conn, calibration['cameras_ref'])
    shop = repair_shops.read_live(conn, camera['repair_shops_ref'])
    if not point['enabled']:
        return {'status': 'unavailable', 'reason': 'consultation_disabled'}
    sample = rates(conn, point['ref'], as_of, window_hours * 3600)
    if not sample.shown:
        return {'status': 'awaiting_maturity', 'pending': sample.pending}
    ctr = (sample.clicked + 1) / (sample.shown + 2)
    a = sample.booked + 1
    b = sample.clicked - sample.booked + 1
    cvr = a / (a + b)
    spread = sqrt(a * b / ((a + b)**2 * (a + b + 1)))
    return {'status': 'estimated', 'entry': point['ref'], 'entry_revision': point['revision'],
            'mature': sample.shown, 'clicks': sample.clicked, 'booked': sample.booked, 'pending': sample.pending,
            'ctr': round(ctr, 4), 'cvr': round(cvr, 4),
            'approx_cvr_90': [round(max(0, cvr - 1.645 * spread), 4), round(min(1, cvr + 1.645 * spread), 4)],
            'booking_capacity': shop['slots'], 'placement': 'show' if cvr * ctr * shop['slots'] >= 1 else 'hold'}


def resolve_entry(conn, forecast_ref):
    """Follow the live forecast chain to the enabled consultation entry."""
    policy = forecasts.read_live(conn, forecast_ref)
    if policy is None:
        raise BusinessError('Forecast policy is unavailable', 404, code='forecast_policy_inactive')
    point = touchpoints.read_live(conn, policy['touchpoints_ref'])
    if point is None or not point['enabled']:
        raise BusinessError('Consultation entry is disabled', code='consultation_disabled')
    return point


def callback_roster(conn, entry, now, window):
    """Return the handover callback list for one consultation entry.

    A consultation number qualifies when the guest read the explanation
    (impression), clicked through into the consultation, a full window has
    matured since the first explanation, and no reservation followed the click
    inside that window. Each qualifying number carries the single shift that
    owns the one callback call it may receive.
    """
    journeys = load_journeys(conn, entry, now)
    roster = []
    for trace in sorted(journeys):
        stage = journeys[trace]
        if not stage['impression']:
            continue
        started = stage['impression'][0]
        boundary = started + window
        if boundary > now:
            continue
        valid_clicks = [time for time in stage['click'] if started <= time <= boundary]
        if not valid_clicks:
            continue
        booked = any(valid_clicks[0] <= time <= boundary for time in stage['reservation'])
        if booked:
            continue
        roster.append({'trace': trace, 'shift': assign_shift(trace)})
    return roster


def list_callbacks(conn, body, role):
    ref = require_text(body, 'forecast', limit=80)
    as_of = instant(require_text(body, 'as_of', limit=30))
    window_hours = require_int(body, 'window_hours', 1, 168, default=24)
    if as_of is None:
        return {'status': 'needs_review', 'reason': 'invalid_as_of'}
    point = resolve_entry(conn, ref)
    window = window_hours * 3600
    roster = callback_roster(conn, point['ref'], as_of, window)
    return {
        'status': 'ready',
        'entry': point['ref'],
        'entry_revision': point['revision'],
        'as_of': body['as_of'],
        'window_hours': window_hours,
        'count': len(roster),
        'roster': roster,
    }
