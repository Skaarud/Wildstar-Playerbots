"""Follow a human party leader using only the Bot Link view."""

from __future__ import annotations

import math

if __package__:
    from .botlink import Bot, flat_distance
    from .telegraphs import Telegraphs
    from .trail import Trail
    from .warrior import Warrior
else:
    from botlink import Bot, flat_distance
    from telegraphs import Telegraphs
    from trail import Trail
    from warrior import Warrior

FOLLOW_DISTANCE = 4.0
FOLLOW_OFFSET = 2.5
MELEE_DISTANCE = 3.0
MELEE_OFFSET = 2.4
MAX_MOVE = 6.0
MOVE_RETRY = 0.85
MOVE_AHEAD = 2.5  # plan the next hop this close to a waypoint: a tick's walk is about 2 m
CHASE_LEASH = 22.0
MAX_HEIGHT_GAP = 3.0
ENGAGEMENT_TTL = 8.0

Intent = tuple[str, dict]


def _live_creature(unit: dict | None) -> bool:
    return bool(unit and unit.get("kind") == "creature" and unit.get("pos")
                and unit.get("stance") in ("hostile", "neutral")
                and unit.get("hp", 0) > 0 and not unit.get("dead"))


class Tactics:
    """One companion's decisions. The caller sends intents in returned order.

    Pass a monotonic timestamp from the clock Bot uses for cooldowns. Consume
    Bot.events once per tick, after step has read the batch.
    """

    def __init__(self, tables=None, warrior: Warrior | None = None, telegraphs: Telegraphs | None = None) -> None:
        self.warrior = warrior or Warrior()
        self.telegraphs = telegraphs or Telegraphs(tables)
        self.world: int | None = None
        self.leader_id: int | None = None
        self.engaged: dict[int, float] = {}
        self.foe: int | None = None
        self.selected = False
        self.destination: list | None = None
        self.move_retry = 0.0
        self.loot_pending = False
        self.last_attack: tuple[int, float] | None = None
        self.trail = Trail()
        self.trail_guid: int | None = None
        self.trailing = False  # whether the latest move_to follows the trail

    def take_notice(self) -> str | None:
        """Why the companion cannot follow, once per problem. The caller prints it."""
        return self.trail.take_notice()

    def may_trail(self, bot: Bot) -> bool:
        """Whether the latest move follows the trail of a leader the bot is still grouped with, in view or not."""
        return self.trailing and self.world == bot.world and self._grouped(bot)

    def step(self, bot: Bot, leader: dict | None, mode: str, now: float) -> list[Intent]:
        """Decide which movement, combat and looting intents to issue this tick."""
        if self.world != bot.world or any(event[0] == "world" for event in bot.events):
            self.__init__(warrior=self.warrior, telegraphs=self.telegraphs)
            self.world = bot.world
        self.telegraphs.observe(bot, now)
        self._track(bot, leader, now)
        if bot.dead:
            trail, guid = self.trail, self.trail_guid
            self.__init__(warrior=self.warrior, telegraphs=self.telegraphs)
            self.world, self.trail, self.trail_guid = bot.world, trail, guid
            return []

        out_of_view = leader is None
        if leader and (not leader.get("pos") or leader.get("dead") or leader.get("hp", 1) <= 0):
            leader = None
        leader_id = leader["guid"] if leader else None
        if self.leader_id != leader_id:
            self.leader_id = leader_id
            self.engaged.clear()
            self.loot_pending = False
            self.last_attack = None

        if self.destination is not None and flat_distance(bot.pos, self.destination) < 0.4:
            self.destination = None
            self.move_retry = 0.0

        intents: list[Intent] = []
        passive = mode not in ("assist", "attack")
        if leader is None or passive:
            self.engaged.clear()
            self.loot_pending = False
            self.last_attack = None
        else:
            self._observe(bot, now)

        target = self._target(bot, leader, mode, now) if leader and not passive else None
        guid = target["guid"] if target else None
        if self.foe != guid:
            self._stop(intents)
            if self.selected:
                intents.append(("target", {"target": None}))
            self.foe, self.selected = guid, False
            if intents:
                return intents

        if not leader or mode not in ("follow", "assist", "attack"):
            if out_of_view and mode in ("follow", "assist") and self._grouped(bot):
                self._follow(bot, 0.0, now, intents)
            else:
                self._stop(intents)
            return intents

        engaged = {u["guid"] for u in bot.units.values() if self._is_engaged(u, now)}
        if target and bot.tier != "parked":
            kick = self.warrior.interrupt(bot, guid, now, engaged, self.leader_id, self.telegraphs)
            if kick:
                self._stop(intents)
                self.last_attack = guid, now
                return intents + kick
        others = [u["pos"] for u in bot.units.values() if _live_creature(u) and u["guid"] not in engaged and u is not target]
        dodge = self.telegraphs.dodge(bot, now, (target or leader)["pos"], others)
        if dodge and dodge.preempt:
            if dodge.intents:
                self.destination, self.trailing = dodge.pos, False
                self.move_retry = now + MOVE_RETRY
            return dodge.intents

        if not target and self.loot_pending and not bot.in_combat and bot.tier != "parked":
            self._stop(intents)
            self.loot_pending = False
            intents.append(("loot", {}))
            return intents

        if target:
            distance = flat_distance(bot.pos, target["pos"])
            if distance > MELEE_DISTANCE:
                if self.telegraphs.danger(target["pos"], now) and not self.telegraphs.danger(bot.pos, now):
                    self._stop(intents)  # wait outside until it has landed
                    return intents
                self._move(bot, target["pos"], MELEE_OFFSET, now, intents)
            else:
                self._stop(intents)
                if not intents and bot.tier != "parked":
                    intents = self.warrior.step(bot, guid, now, engaged, self.leader_id, self.telegraphs)
                    if intents:
                        self.last_attack = guid, now
                        self.selected |= intents[-1][0] == "attack"
            return intents

        distance = flat_distance(bot.pos, leader["pos"])
        if not self._beside(bot, leader):
            self._follow(bot, FOLLOW_OFFSET, now, intents)
        elif not self.trailing or distance <= FOLLOW_OFFSET + 0.5:
            self._stop(intents)  # else let the last hop end: stopping at the edge would stutter
        return intents

    @staticmethod
    def _beside(bot: Bot, leader: dict) -> bool:
        return (flat_distance(bot.pos, leader["pos"]) <= FOLLOW_DISTANCE
                and abs(bot.pos[1] - leader["pos"][1]) <= MAX_HEIGHT_GAP)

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

    def _follow(self, bot: Bot, short: float, now: float, intents: list[Intent]) -> None:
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

    def _observe(self, bot: Bot, now: float) -> None:
        for event in bot.events:
            kind, *data = event
            if kind in ("leave", "dead", "combat"):
                guid = data[0]
                if kind == "leave" or (kind == "dead" and data[1]) or (kind == "combat" and not data[1]):
                    self.engaged.pop(guid, None)
            elif kind == "damage":
                guid, hit = data
                attacker = hit.get("by")
                if hit.get("killed"):
                    self.engaged.pop(guid, None)
                elif attacker == self.leader_id and _live_creature(bot.units.get(guid)):
                    self.engaged[guid] = now
                elif guid == self.leader_id and _live_creature(bot.units.get(attacker)):
                    self.engaged[attacker] = now
            elif kind == "loot" and data[1]:
                # The notify names the corpse and is sent only to eligible viewers.
                recent = self.last_attack
                if data[0] == self.foe or (recent and data[0] == recent[0] and now - recent[1] <= ENGAGEMENT_TTL):
                    self.loot_pending = True

        self.engaged = {guid: seen for guid, seen in self.engaged.items()
                        if now - seen <= ENGAGEMENT_TTL and _live_creature(bot.units.get(guid))}

    def _is_engaged(self, unit: dict, now: float) -> bool:
        return (unit.get("target") == self.leader_id and unit.get("combat") is not False
                or now - self.engaged.get(unit["guid"], -math.inf) <= ENGAGEMENT_TTL)

    def _target(self, bot: Bot, leader: dict, mode: str, now: float) -> dict | None:
        def eligible(unit: dict | None) -> bool:
            return (_live_creature(unit)
                    and abs(bot.pos[1] - unit["pos"][1]) <= MAX_HEIGHT_GAP
                    and flat_distance(leader["pos"], unit["pos"]) <= CHASE_LEASH
                    and (unit["stance"] == "hostile" or mode == "attack" or self._is_engaged(unit, now)))

        chosen = bot.units.get(leader.get("target"))
        if mode == "attack":
            return chosen if eligible(chosen) else None

        if eligible(chosen) and self._is_engaged(chosen, now):
            return chosen
        current = bot.units.get(self.foe)
        if eligible(current) and self._is_engaged(current, now):
            return current
        return min(
            (unit for unit in bot.units.values() if eligible(unit) and self._is_engaged(unit, now)),
            key=lambda unit: (-self.engaged.get(unit["guid"], -math.inf),
                              flat_distance(bot.pos, unit["pos"])),
            default=None,
        )

    def _move(self, bot: Bot, pos: list, within: float, now: float, intents: list[Intent]) -> None:
        if now < self.move_retry:
            return
        distance = flat_distance(bot.pos, pos)
        fraction = min(MAX_MOVE, distance - within) / distance
        self.destination = [a + (b - a) * fraction for a, b in zip(bot.pos, pos)]
        self.trailing = False
        intents.append(("move_to", {"pos": self.destination}))
        self.move_retry = now + MOVE_RETRY

    def _stop(self, intents: list[Intent]) -> None:
        if self.destination is not None:
            intents.append(("stop", {}))
            self.destination = None
        self.trailing = False
        self.move_retry = 0.0
