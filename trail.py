"""Walk where the leader walked: a breadcrumb trail for a server without pathfinding."""

from __future__ import annotations

import math

if __package__:
    from .botlink import Bot, flat_distance
else:
    from botlink import Bot, flat_distance

SPACING = 1.5  # metres between breadcrumbs
MAX_POINTS = 600  # about 900 m; the oldest go first
WIDTH = 1.0  # how far a hop may stray from the breadcrumbs it skips
ON_TRAIL = 1.5
HOP = 6.0
CATCH_UP_HOP = 18.0  # well under the server's 200 m
CATCH_UP_FROM = 15.0
JOIN_DISTANCE = 40.0  # the longest straight walk over ground the leader was not seen on
JOIN_HEIGHT = 3.0
LOOP_HOP = 4.0  # a detour may be skipped by a level hop this short
LOOP_HEIGHT = 1.5
LOOP_LENGTH = 12.0
JUMP = 15.0  # a leader who moves further than this plus JUMP_SPEED did not walk
JUMP_SPEED = 20.0
HEIGHT_SLACK = 1.5  # hops and terrain snapping change height without leaving the trail
ARRIVED = 0.5
MOVE_AHEAD = 2.5  # plan the next hop this close to a waypoint: a tick's walk is about 2 m
MOVE_RETRY = 0.85
PERSIST = 2.0  # seconds a problem must last before it is worth a line
REPEAT = 15.0  # seconds before the same line may be said again

NOTICES = {
    "waiting": "Lost sight of the leader. Waiting where they were last seen.",
    "far": "The leader is too far away and no trail leads there. Come closer.",
    "height": "The leader is too far above or below and no walkable trail leads there.",
    "jumped": "The leader moved too far at once to follow. Come back or closer.",
}


def _lerp(a: list, b: list, share: float) -> list:
    return [x + (y - x) * share for x, y in zip(a, b)]


def _project(pos: list, a: list, b: list) -> list:
    """The point of the segment a-b closest to pos."""
    along = [y - x for x, y in zip(a, b)]
    square = sum(d * d for d in along)
    if not square:
        return list(a)
    share = sum((p - x) * d for p, x, d in zip(pos, a, along)) / square
    return _lerp(a, b, min(1.0, max(0.0, share)))


def _gap(a: list, b: list) -> float:
    return math.hypot(flat_distance(a, b), max(0.0, abs(a[1] - b[1]) - HEIGHT_SLACK))


def _length(path: list) -> float:
    return sum(math.dist(a, b) for a, b in zip(path, path[1:]))


class Trail:
    """The leader's recent path. `observe` every position seen, then ask `plan` for the next waypoint.

    A leg is a stretch the leader was seen to walk; its last point is their
    newest position. A teleport, or a long walk out of view, starts a new leg.
    Only the newest two are kept: the companion finishes the old one if it
    cannot reach the new one.
    """

    def __init__(self) -> None:
        self.leader = None
        self.reset()

    def reset(self) -> None:
        self.legs: list[list] = []
        self.seen_at = 0.0
        self.status: str | None = None
        self.status_since = 0.0
        self.announced = False
        self.said: dict[str, float] = {}
        self.notice: str | None = None

    def track(self, leader) -> None:
        """Name whose trail this is. A different leader starts afresh."""
        if leader != self.leader:
            self.leader = leader
            self.reset()

    def observe(self, pos: list, now: float) -> None:
        pos = list(pos)
        reach = min(JOIN_DISTANCE, JUMP + JUMP_SPEED * max(0.0, now - self.seen_at))
        self.seen_at = now
        if not self.legs or math.dist(self.legs[-1][-1], pos) > reach:
            self.legs = self.legs[-1:] + [[pos]]
            return
        leg = self.legs[-1]
        if len(leg) > 1 and math.dist(leg[-2], leg[-1]) < SPACING:
            leg[-1] = pos
        elif leg[-1] != pos:
            leg.append(pos)
        del leg[:-MAX_POINTS]

    def settle(self) -> None:
        """The companion is beside the leader: what led here is done with."""
        self.legs = [self.legs[-1][-1:]] if self.legs else []
        self.status = None

    def plan(self, pos: list, now: float, short: float = 0.0) -> list | None:
        """The next waypoint from pos, or None to stand still (`status` says why).

        The walk ends `short` metres before the leader. Pass 0 when they are
        out of view, to go all the way to where they were last seen.
        """
        problem = None
        for number in range(len(self.legs) - 1, -1, -1):
            leg, newest = self.legs[number], number == len(self.legs) - 1
            index, point = self._nearest(pos, leg)
            flat = flat_distance(pos, point)
            if flat > JOIN_DISTANCE or abs(pos[1] - point[1]) > max(JOIN_HEIGHT, flat * 0.5):
                problem = problem or ("jumped" if number else "far" if flat > JOIN_DISTANCE else "height")
                continue
            if newest:
                self.legs = [leg]
            path = self._ahead(pos, leg, index, point)
            if newest and short:
                path = self._shorten(pos, path, short)
            while path and flat_distance(pos, path[0]) < ARRIVED and abs(pos[1] - path[0][1]) <= JOIN_HEIGHT:
                path.pop(0)
            if not path:
                problem = problem or (None if short else "waiting")
                break
            waypoint = self._hop(pos, path)
            rise = waypoint[1] - pos[1]
            if rise > JOIN_HEIGHT and rise > 2 * flat_distance(pos, waypoint):
                problem = problem or "height"  # a lift or a jump pad: nothing to walk on
                break
            self._report(None, now)
            return waypoint
        self._report(problem, now)
        return None

    def take_notice(self) -> str | None:
        """A line for the player, once per problem rather than once per tick."""
        notice, self.notice = self.notice, None
        return notice

    def _report(self, status: str | None, now: float) -> None:
        if status != self.status:
            self.status, self.status_since, self.announced = status, now, False
        if status is None:
            self.notice = None
        elif (not self.announced and now - self.status_since >= (0.0 if status == "waiting" else PERSIST)
              and now - self.said.get(status, -math.inf) >= REPEAT):
            self.announced, self.said[status], self.notice = True, now, NOTICES[status]

    @staticmethod
    def _nearest(pos: list, leg: list) -> tuple[int, list]:
        """The leg's closest point to pos, and the index of the breadcrumb before it. Ties go to the older."""
        best, found = _gap(pos, leg[0]), (0, leg[0])
        for index, (a, b) in enumerate(zip(leg, leg[1:])):
            point = _project(pos, a, b)
            gap = _gap(pos, point)
            if gap < best - 1e-6:
                best, found = gap, (index, point)
        return found

    @staticmethod
    def _ahead(pos: list, leg: list, index: int, point: list) -> list:
        """The breadcrumbs still to walk. Forgets those behind the companion."""
        gap = _gap(pos, point)
        if gap <= ON_TRAIL:
            leg[:] = [point] + leg[index + 1:]
            index = 0
        walked, skip = math.dist(point, leg[index + 1]) if len(leg) > index + 1 else 0.0, None
        for i in range(index + 1, len(leg)):
            if i > index + 1:
                walked += math.dist(leg[i - 1], leg[i])
            hop = flat_distance(pos, leg[i])
            if (hop <= LOOP_HOP and abs(pos[1] - leg[i][1]) <= LOOP_HEIGHT
                    and walked > max(LOOP_LENGTH, 3 * hop)):
                skip = i
        if skip is not None:
            del leg[:skip]
            return list(leg)
        ahead = leg[index + 1:]
        return [point] + ahead if gap > WIDTH or not ahead else ahead

    @staticmethod
    def _shorten(pos: list, path: list, short: float) -> list:
        path = [pos] + path
        while len(path) > 1:
            last = math.dist(path[-2], path[-1])
            if last > short:
                path[-1] = _lerp(path[-1], path[-2], short / last)
                break
            short -= last
            path.pop()
        return path[1:]

    @staticmethod
    def _hop(pos: list, path: list) -> list:
        """The furthest point reachable in one straight line that stays on the trail."""
        limit = CATCH_UP_HOP if _length([pos] + path) > CATCH_UP_FROM else HOP
        best = path[0]
        for i, point in enumerate(path):
            if any(_gap(p, _project(p, pos, point)) > WIDTH for p in path[:i]):
                break
            distance = flat_distance(pos, point)
            if distance > limit:
                return _lerp(pos, point, limit / distance)
            best = point
        return list(best)


class Follower:
    """Walking a leader's trail, for a brain with `world`, `destination`, `move_retry`, `_beside` and `_stop`."""

    def __init__(self) -> None:
        self.trail = Trail()
        self.trail_guid: int | None = None
        self.trailing = False  # whether the latest move_to follows the trail

    def arrived(self) -> None:
        """The bot was put beside its leader: the way there, and any walk begun before, are done with."""
        self.trail.reset()
        self.destination, self.trailing, self.move_retry = None, False, 0.0

    def take_notice(self) -> str | None:
        """Why the companion cannot follow, once per problem. The caller prints it."""
        return self.trail.take_notice()

    def may_trail(self, bot: Bot) -> bool:
        """Whether the latest move follows the trail of a leader the bot is still grouped with, in view or not."""
        return self.trailing and self.world == bot.world and self._grouped(bot)

    def _grouped(self, bot: Bot) -> bool:
        """Whether the group is still led by the player whose trail this is."""
        group = bot.group or {}
        return any(m["name"] == self.trail.leader and m["character"] == group.get("leader")
                   for m in group.get("members", []))

    def _track(self, bot: Bot, leader: dict | None, now: float) -> None:
        """Record where the leader walked, in every mode, from each position since the last tick."""
        if leader:
            self.trail.track(leader.get("name") or leader["guid"])
            self.trail_guid = leader["guid"]
        elif not self._grouped(bot):
            self.trail.track(None)
            self.trail_guid = None
        seen = []
        for event in bot.events:
            if event[0] == "world":
                seen.clear()  # what came before it was in the old world
            elif event[0] == "pos" and event[1] == self.trail_guid:
                seen.append(event[2])
        for pos in seen:
            self.trail.observe(pos, now)
        if leader and leader.get("pos"):
            self.trail.observe(leader["pos"], now)
            if self._beside(bot, leader):
                self.trail.settle()

    def _follow(self, bot: Bot, short: float, now: float, intents: list) -> None:
        """Walk the leader's trail, one waypoint per intent."""
        waypoint = self.trail.plan(bot.pos, now, short)
        if waypoint is None:
            self._stop(intents)
            return
        if self.destination is not None and now < self.move_retry and (
                flat_distance(bot.pos, self.destination) > MOVE_AHEAD
                or flat_distance(waypoint, self.destination) < 0.3):
            return
        self.destination, self.trailing = waypoint, True
        intents.append(("move_to", {"pos": waypoint}))
        self.move_retry = now + MOVE_RETRY
