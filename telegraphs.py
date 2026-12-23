"""Enemy casts and the ground they threaten: what to interrupt and where to step.

A cast_start percept names each telegraph's TelegraphDamage id and where the
server already placed it (row offsets included). Shapes and timings come from
the extracted client tables; without them nothing is dodged. The geometry
follows the server's BezgelorCore.Telegraph: flat distances, yaw 0 faces -z.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

if __package__:
    from .botlink import Bot, flat_distance
else:
    from botlink import Bot, flat_distance

CIRCLE, RING, SQUARE, CROSS, CONE, PIE, ELLIPSE, RECTANGLE, LONG_CONE = range(9)
# The server lets only this ellipsoid row hit (telegraph.ex, @ellipsoids).
HITTING_ELLIPSES = {7403}
HIDDEN = 0x40  # telegraphDamageFlags: never drawn, so it is the real hit area

RUN_SPEED = 7.0
HIT_RADIUS = 1.0  # a player's, as the server's own simulated bots assume
CASTER_RADIUS = 2.0  # assumed: percepts do not give a creature's size
CLEARANCE = 0.8
SEARCH_STEP = 0.5
SEARCH_RADIUS = 20.0
AVOID_RADIUS = 9.0
STALENESS = 0.3  # a percept may have waited a whole tick
LANDING_GRACE = 0.4
MAX_LIFETIME = 30.0
CAST_COMMITMENT = 1.1  # one more attack, its answer and the next tick
MOVE_RETRY = 1.0
MIN_INTERRUPT_CAST = 0.5
MIN_INTERRUPT_LEFT = 0.35  # Kick lands 166 ms after it starts
UNKNOWN_CAST = 1.5

Intent = tuple[str, dict]


class Shape(NamedTuple):
    id: int
    kind: int
    p0: float = 0.0
    p1: float = 0.0
    p2: float = 0.0
    hidden: bool = False
    end: float = 0.0  # seconds the client draws it, 0 when the row does not say


class Placed(NamedTuple):
    shape: Shape
    pos: list
    yaw: float
    lands: float
    ends: float


class Timing(NamedTuple):
    lands: float  # seconds from the start to the first hit
    lasts: float  # seconds the cast bar runs


def inside(shape: Shape, origin, yaw: float, point, hit_radius: float = HIT_RADIUS,
           caster_radius: float = 0.0) -> bool:
    """Whether a unit at point is hit. origin and yaw are the placed telegraph's.

    Like the server, only half of each hit radius counts. The extra edge test
    for cones applies to player casters only and is left out.
    """
    kind, p0, p1, p2 = shape.kind, shape.p0, shape.p1, shape.p2
    hit, body = hit_radius / 2, caster_radius / 2
    dx, dz = point[0] - origin[0], point[2] - origin[2]
    distance = math.hypot(dx, dz)
    along = -dx * math.sin(yaw) - dz * math.cos(yaw)
    across = -dx * math.cos(yaw) + dz * math.sin(yaw)
    if kind == CIRCLE:
        return distance <= p0 + hit
    if kind == RING:
        return p0 - hit <= distance <= p1 + hit
    if kind in (CONE, LONG_CONE):
        return _in_angle(dx, dz, yaw, distance, hit, p0 - body, p1 + body, p2 + p0 / 2)
    if kind == PIE:
        # param02 is the gap in front, not the slice (telegraph.ex).
        return distance - hit <= p1 and not _in_angle(dx, dz, yaw, distance, hit, 0, p1, p2)
    if kind in (SQUARE, RECTANGLE):
        if abs(point[1] - origin[1]) >= p1:
            return False
        back = 0 if kind == RECTANGLE else -p2
        return math.hypot(max(abs(across) - p0, 0), max(along - p2, back - along, 0)) <= hit
    if kind == CROSS:
        wide, long = p0 / 2 + hit, p2 / 2 + hit
        a, b = abs(along), abs(across)
        return a <= long and b <= wide or b <= long and a <= wide
    if kind == ELLIPSE and shape.id in HITTING_ELLIPSES:
        return (abs(point[1] - origin[1]) < p1
                and (along / (p2 + hit)) ** 2 + (across / (p0 + hit)) ** 2 <= 1)
    return False


def _in_angle(dx, dz, yaw, distance, hit, start, radius, angle) -> bool:
    if distance - hit > radius or distance + hit < start:
        return False
    turn = math.remainder(math.atan2(-dz, dx) - math.pi / 2 - yaw, math.tau)
    return abs(math.degrees(turn)) <= angle / 2


def _hits(area: Placed, point) -> bool:
    return inside(area.shape, area.pos, area.yaw, point, HIT_RADIUS, CASTER_RADIUS)


_AROUND = [(0.0, 0.0)] + [(math.cos(k * math.pi / 4), math.sin(k * math.pi / 4)) for k in range(8)]


def _clear(active, point) -> bool:
    # Cones have no hit radius at their sides, so test the ground around too.
    x, y, z = point
    return not any(_hits(area, (x + CLEARANCE * a, y, z + CLEARANCE * b))
                   for area in active for a, b in _AROUND)


def safe_point(bot_pos, active, prefer_near=None, avoid=()) -> list | None:
    """The nearest point outside all active telegraphs, or None when already
    safe or when no such point is within SEARCH_RADIUS.

    prefer_near breaks ties between equally near points. Points close to avoid
    (creatures nobody has engaged) are used only when there is no other way.
    """
    if not any(_hits(area, bot_pos) for area in active):
        return None
    x, y, z = bot_pos
    fallback = None
    for ring in range(1, round(SEARCH_RADIUS / SEARCH_STEP) + 1):
        distance = ring * SEARCH_STEP
        points = [[x + distance * math.cos(k * math.tau / 24), y, z + distance * math.sin(k * math.tau / 24)]
                  for k in range(24)]
        if prefer_near is not None:
            points.sort(key=lambda p: round(flat_distance(p, prefer_near), 6))
        for point in points:
            if _clear(active, point):
                if not any(flat_distance(point, other) < AVOID_RADIUS for other in avoid):
                    return point
                fallback = fallback or point
    return fallback


class Tables:
    """The shapes and cast timings the percepts leave out. Empty is valid."""

    def __init__(self, shapes: dict[int, Shape] | None = None, timings: dict[int, Timing] | None = None):
        self.shapes, self.timings = shapes or {}, timings or {}

    @classmethod
    def load(cls, folder) -> Tables:
        shapes = {r[0]: Shape(*r) for r in _rows(folder, "TelegraphDamage.json", _shape)}
        methods = dict(_rows(folder, "Spell4Base.json", lambda r: (_id(r), r.get("castMethod") or 0)))
        phases: dict[int, list] = {}
        for spell, order, delay in _rows(folder, "SpellPhase.json", lambda r: (
                r["spell4IdOwner"], r.get("orderIndex") or 0, r.get("phaseDelay") or 0)):
            phases.setdefault(spell, []).append((order, delay / 1000))
        timings = {}
        for spell, base, cast, wait, longest, pulse in _rows(folder, "spells.json", lambda r: (
                _id(r), r.get("base_spell_id"), *((r.get(k) or 0) / 1000 for k in (
                    "cast_time", "channel_initial_delay", "channel_max_time", "channel_pulse_time")))):
            method = methods.get(base, 0)
            # The server's CastMethod.schedule and duration.
            if method in (1, 3) and longest > 0 and pulse > 0:
                timings[spell] = Timing(wait, longest)
            elif method == 8 and spell in phases:
                at, times = 0, []
                for _, delay in sorted(phases[spell]):
                    at += delay
                    times.append(at)
                timings[spell] = Timing(next((t for t in times if t > 0), 0), max(cast, at))
            else:
                timings[spell] = Timing(cast, cast)
        return cls(shapes, timings)


def _id(row: dict) -> int:
    return row["ID"] if "ID" in row else row["id"]


def _shape(r: dict) -> tuple:
    return (_id(r), r.get("damageShapeEnum") or 0, *(float(r.get(k) or 0) for k in ("param00", "param01", "param02")),
            bool((r.get("telegraphDamageFlags") or 0) & HIDDEN), (r.get("telegraphTimeEndMs") or 0) / 1000)


def _rows(folder, name: str, slim) -> list:
    """The table's rows cut down by slim while parsing: spells.json is 50 MB."""
    def hook(row):
        try:
            return slim(row)
        except (KeyError, TypeError, ValueError):
            return row  # the table around the rows, or a row we cannot use

    try:
        with open(Path(folder) / name, encoding="utf-8") as file:
            table = json.load(file, object_hook=hook)
        rows = next((v for v in table.values() if isinstance(v, list)), []) if isinstance(table, dict) else []
        return [r for r in rows if isinstance(r, tuple)]
    except (OSError, ValueError, TypeError) as error:
        print(f"No {name}: {error}. Telegraph dodging is limited.", flush=True)
        return []


@dataclass
class Cast:
    id: int
    caster: int
    spell: int
    target: int | None
    seen: float
    ends: float  # when its bar is full
    lasts: float | None  # None: the tables do not know the spell
    drawn: bool
    areas: list[Placed] = field(default_factory=list)

    def interruptible(self, now: float) -> bool:
        if self.lasts is None and not self.drawn:
            return False  # most likely an instant swing
        return (self.lasts is None or self.lasts >= MIN_INTERRUPT_CAST) and self.ends - now >= MIN_INTERRUPT_LEFT


class Dodge(NamedTuple):
    pos: list
    left: float  # seconds until the first threatening hit
    preempt: bool  # walk now instead of casting once more
    intents: list  # empty while the bot is already on its way


class Telegraphs:
    """Enemy casts in progress. Call observe once per tick, before Bot.events is cleared."""

    def __init__(self, tables: Tables | None = None):
        self.tables = tables or Tables()
        self.casts: dict[int, Cast] = {}
        self.destination: list | None = None
        self.moved_at = -math.inf

    def observe(self, bot: Bot, now: float) -> None:
        for kind, *data in bot.events:
            if kind == "world":
                self.casts.clear()
                self.destination = None
            elif kind == "cast_start":
                self._started(bot, data[0], data[1], now)
            elif kind == "cast_end":
                self.casts.pop(data[0], None)
            elif kind == "leave" or kind == "dead" and data[1]:
                self.casts = {i: c for i, c in self.casts.items() if c.caster != data[0]}
        self.casts = {i: c for i, c in self.casts.items()
                      if now < max([c.ends] + [a.ends for a in c.areas])}

    def _started(self, bot: Bot, caster: int, cast: dict, now: float) -> None:
        unit = bot.units.get(caster) or {}
        if caster == bot.guid or unit.get("kind") != "creature" or unit.get("stance") not in ("hostile", "neutral"):
            return
        drawn = cast.get("telegraphs") or []
        timing = self.tables.timings.get(cast.get("spell"))
        lands, lasts = timing or (0.0, UNKNOWN_CAST)
        start = now - STALENESS
        shapes = [(self.tables.shapes[t["id"]], t) for t in drawn
                  if t.get("id") in self.tables.shapes and t.get("pos")]
        if any(shape.hidden for shape, _ in shapes):
            shapes = [(shape, t) for shape, t in shapes if shape.hidden]
        areas = []
        for shape, t in shapes:
            # A spell without a cast bar may still warn: it hits when its drawing ends.
            until = max(lasts if timing else 0.0, shape.end)
            if until:
                first = lands if timing and timing.lasts else shape.end or lands
                areas.append(Placed(shape, t["pos"], t.get("yaw") or 0.0, start + first,
                                    now + min(until + LANDING_GRACE, MAX_LIFETIME)))
        self.casts[cast["cast"]] = Cast(cast["cast"], caster, cast.get("spell"), cast.get("target"), now,
                                        start + lasts, timing and timing.lasts, bool(drawn), areas)

    def casting(self, guid: int, now: float) -> Cast | None:
        """The unit's cast that is worth an interrupt, the one ending last."""
        found = [c for c in self.casts.values() if c.caster == guid and c.interruptible(now)]
        return max(found, key=lambda c: c.ends, default=None)

    def active(self, now: float) -> list[Placed]:
        return [a for c in self.casts.values() for a in c.areas if now < a.ends]

    def danger(self, pos, now: float) -> bool:
        """Whether standing at pos would be hit: do not chase a target into it."""
        return any(_hits(area, pos) for area in self.active(now))

    def dodge(self, bot: Bot, now: float, prefer_near=None, avoid=()) -> Dodge | None:
        """The walk out of danger, or None. While preempt is set the caller must
        issue only intents, even when they are empty: the bot is on its way."""
        active = self.active(now)
        threats = [a for a in active if _hits(a, bot.pos)]
        going = self.destination
        if going and (not active or flat_distance(bot.pos, going) < 0.4 or not _clear(active, going)):
            going = self.destination = None
        if not threats and not going:
            return None
        goal = going or safe_point(bot.pos, active, prefer_near, avoid)
        if goal is None:
            return None
        travel = flat_distance(bot.pos, goal) / RUN_SPEED
        if threats and travel > max(a.ends for a in threats) - now:
            self.destination = None
            return None  # it lands before we are out: keep fighting
        left = min((a.lands for a in threats), default=now) - now
        if not going and left > travel + CAST_COMMITMENT:
            return Dodge(goal, left, False, [])
        intents: list[Intent] = []
        if not going or now - self.moved_at >= MOVE_RETRY:
            # interrupt: accept the move during our own cast; the body walks when it is over.
            intents.append(("move_to", {"pos": goal, "interrupt": True}))
            self.destination, self.moved_at = goal, now
        return Dodge(goal, left, True, intents)
