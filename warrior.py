"""The Warrior's rotation: whatever the action bar offers, one press at a time."""

from __future__ import annotations

import math
from typing import NamedTuple

if __package__:
    from .botlink import Bot, flat_distance
    from .link import Interrupts, open_slots, resource
else:
    from botlink import Bot, flat_distance
    from link import Interrupts, open_slots, resource

COST = 250  # kinetic energy for Rampage and Whirlwind
IDLE_RESET = 10.0
RAMPAGE_TAPS = 4
RAMPAGE_WINDOW = 4.0
CROWD = 3
HURT = 0.5
KICK_REACH = 6.0
MARGIN = 2.0  # room for hitboxes and movement around an ability's area


class Ability(NamedTuple):
    """Tier-one data (spells.json, TelegraphDamage.json). half is the cone's
    half angle in degrees with a margin, 180 for a circle around the Warrior."""
    spell: int
    lock: float  # its global cooldown or channel, slightly rounded up
    cooldown: float
    reach: float
    half: float
    gain: int = 0


# The action bar reports Spell4Base ids, while cooldowns report Spell4 ids.
RELENTLESS_STRIKES = 18309
RAMPAGE = 37968
KICK = 38017
LEAP = 18359
WHIRLWIND = 19778
MENACING_STRIKE = 39339
ATOMIC_SURGE = 18578
SAVAGE_STRIKE = 36860
ABILITIES = {
    RELENTLESS_STRIKES: Ability(32078, 0.8, 0, 7, 55, 180),
    RAMPAGE: Ability(58524, 0.6, 8, 7, 55),
    KICK: Ability(58591, 0, 20, 7, 55),  # outside the global cooldown
    LEAP: Ability(32128, 1.0, 15, 6, 180),
    WHIRLWIND: Ability(33802, 2.6, 6, 7, 180),
    MENACING_STRIKE: Ability(61053, 1.3, 0, 7, 65, 150),
    ATOMIC_SURGE: Ability(32351, 0.3, 20, 12, 180),
    SAVAGE_STRIKE: Ability(57248, 1.3, 9, 9, 50, 200),
}
LEVELS = {RELENTLESS_STRIKES: 1, RAMPAGE: 1, KICK: 1, LEAP: 4, WHIRLWIND: 5, MENACING_STRIKE: 6, ATOMIC_SURGE: 6,
          SAVAGE_STRIKE: 9}  # SpellLevel
# What to put on the bar first. The last ones fill slots the rotation has nothing better for.
BARS = {
    "dps": (RELENTLESS_STRIKES, RAMPAGE, KICK, WHIRLWIND, SAVAGE_STRIKE, MENACING_STRIKE, ATOMIC_SURGE, LEAP),
    "tank": (RELENTLESS_STRIKES, RAMPAGE, KICK, ATOMIC_SURGE, MENACING_STRIKE, WHIRLWIND, SAVAGE_STRIKE, LEAP),
}
Intent = tuple[str, dict]


def desired_bar(level: int, role: str = "dps") -> list[int]:
    """The Spell4Base ids for slots 0, 1, ... of a Warrior's bar at this level."""
    return [base for base in BARS[role] if LEVELS[base] <= level][:open_slots(level)]


def _live(unit: dict | None) -> bool:
    return bool(unit and unit.get("kind") == "creature" and unit.get("pos")
                and unit.get("stance") in ("hostile", "neutral")
                and unit.get("hp", 0) > 0 and not unit.get("dead"))


def clear_to_hit(bot: Bot, target: dict, engaged, reach: float = 7, half: float = 55) -> bool:
    """Whether an area aimed at target spares every creature not in engaged."""
    aim_x, aim_z = target["pos"][0] - bot.pos[0], target["pos"][2] - bot.pos[2]
    aim, cosine = math.hypot(aim_x, aim_z), math.cos(math.radians(half))
    for unit in bot.units.values():
        if not _live(unit) or unit["guid"] == target["guid"] or unit["guid"] in engaged:
            continue
        x, z = unit["pos"][0] - bot.pos[0], unit["pos"][2] - bot.pos[2]
        distance = math.hypot(x, z)
        if distance <= 2 or distance <= reach + MARGIN and (
                half >= 180 or x * aim_x + z * aim_z >= cosine * distance * aim):
            return False
    return True


class Warrior:
    """Call step every tick in melee reach: it paces itself. Report each cast's
    answer through result, or refusals go unnoticed.

    engaged holds the guids that may be hit besides the target. casts is a
    telegraphs.Telegraphs (or anything with casting(guid, now) and active(now)).
    """

    def __init__(self, role: str = "dps", leap: bool = False, interrupts: Interrupts | None = None) -> None:
        self.role, self.leap = role, leap
        self.interrupts = interrupts or Interrupts()
        self.energy = 0  # a guess, unless the server tells the kinetic energy
        self.cast_at = 0.0
        self.pressed_at = -math.inf
        self.rampage_left = 0
        self.rampage_until = 0.0
        self.again: dict[int, float] = {}
        self.last: tuple | None = None

    def step(self, bot: Bot, guid: int, now: float, engaged=(), leader_id: int | None = None,
             casts=None) -> list[Intent]:
        target = bot.units.get(guid)
        if not _live(target):
            return []
        kick = self.interrupt(bot, guid, now, engaged, leader_id, casts)
        if kick or now < self.cast_at:
            return kick
        if now - self.pressed_at > IDLE_RESET:
            self.energy = 0
        if (told := resource(bot, "class")) is not None:
            self.energy = told
        if self.rampage_left and now >= self.rampage_until:
            self.rampage_left = 0
            self.again[RAMPAGE] = now + 1.0  # the window closed: its cooldown percept is due

        def usable(base: int) -> bool:
            a = ABILITIES[base]
            return self._ready(bot, base, now) and clear_to_hit(bot, target, engaged, a.reach, a.half)

        if self.rampage_left and usable(RAMPAGE):
            return self._press(bot, RAMPAGE, guid, now)
        if self.role == "tank" and usable(ATOMIC_SURGE):
            return self._press(bot, ATOMIC_SURGE, guid, now)
        near = sum(1 for u in bot.units.values() if _live(u) and (u["guid"] in engaged or u["guid"] == guid)
                   and flat_distance(bot.pos, u["pos"]) <= ABILITIES[WHIRLWIND].reach)
        if near >= CROWD and self.energy >= COST and usable(WHIRLWIND):
            return self._press(bot, WHIRLWIND, guid, now)
        if self.energy >= COST and usable(RAMPAGE):
            return self._press(bot, RAMPAGE, guid, now)
        # Savage Strike stands still for 1.2 s: not while something is about to land.
        if not (casts and casts.active(now)) and usable(SAVAGE_STRIKE):
            return self._press(bot, SAVAGE_STRIKE, guid, now)
        builders = [RELENTLESS_STRIKES, MENACING_STRIKE]
        if self.role == "tank" or bot.hp < HURT:
            builders.reverse()  # Menacing Strike heals
        for base in builders:
            if usable(base):
                return self._press(bot, base, guid, now)
        if not any(base in bot.abilities.values() for base in builders) and clear_to_hit(bot, target, engaged):
            # One press per intent. The default attack can proxy the Warrior builder.
            return self._press(bot, None, guid, now)
        return []

    def interrupt(self, bot: Bot, guid: int | None, now: float, engaged=(), leader_id: int | None = None,
                  casts=None) -> list[Intent]:
        """Kick a cast by the target, else by a creature on the leader or on us.
        Useful before closing in too: Kick reaches further than melee range."""
        if casts is None or not self._ready(bot, KICK, now):
            return []
        ours = {bot.guid, leader_id} - {None}
        found = [u for u in bot.units.values() if _live(u) and (u["guid"] == guid or u.get("target") in ours)
                 and flat_distance(bot.pos, u["pos"]) <= KICK_REACH and casts.casting(u["guid"], now)
                 and self.interrupts.worth(bot, u, now)]
        for unit in sorted(found, key=lambda u: u["guid"] != guid):
            if clear_to_hit(bot, unit, engaged, ABILITIES[KICK].reach, ABILITIES[KICK].half):
                self.interrupts.claim(bot, unit, now)
                return self._press(bot, KICK, unit["guid"], now)
        return []

    def gap_close(self, bot: Bot, guid: int, now: float, engaged=()) -> list[Intent]:
        """Leap at a target it lands near. Off unless leap is set: the row moves
        the player's client 20 m straight ahead, and a Bot Link body does not
        carry that move out."""
        target = bot.units.get(guid)
        if not (self.leap and _live(target) and now >= self.cast_at and self._ready(bot, LEAP, now)
                and 16 <= flat_distance(bot.pos, target["pos"]) <= 23):
            return []
        # It lands on what stands around the target, not around us.
        if any(_live(u) and u["guid"] != guid and u["guid"] not in engaged
               and flat_distance(u["pos"], target["pos"]) <= ABILITIES[LEAP].reach + 2 * MARGIN
               for u in bot.units.values()):
            return []
        return self._press(bot, LEAP, guid, now)

    def result(self, ok: bool, reason: str | None = None, why: str | None = None, now: float = 0.0) -> None:
        """The answer to the last cast. why is cast_refused's detail."""
        if self.last is None:
            return
        base, energy, left, until = self.last
        self.last = None
        why = why or reason
        ability = ABILITIES.get(base)
        if ok:
            # Rampage's cooldown starts when its last tap or its window ends.
            if ability and ability.cooldown and (base != RAMPAGE or not self.rampage_left):
                self.again[base] = now + ability.cooldown
            return
        self.energy, self.rampage_left, self.rampage_until = energy, left, until
        self.again.pop(base, None)
        self.cast_at = now + 0.3
        if why == "no_resource":
            self.energy = self.rampage_left = 0
            self.cast_at = now
            self.again[base] = now + 0.5  # the percept with the true energy may still be on its way
        elif why in ("cooldown", "no_charges"):
            if base == RAMPAGE:
                self.rampage_left = 0
            self.again[base] = now + 1.0
        elif why in ("empty_slot", "unknown_spell", "prerequisite"):
            if base == RAMPAGE:
                self.rampage_left = 0
            self.again[base] = now + 10.0
        elif why not in ("casting", "already_casting", "replaced", "no_answer"):
            self.cast_at = now + 1.0  # controlled, no line of sight, yield_to_player ...

    def _ready(self, bot: Bot, base: int, now: float) -> bool:
        return base in bot.abilities.values() and now >= max(
            self.again.get(base, -math.inf), bot.cooldowns.get(base, -math.inf),
            bot.cooldowns.get(ABILITIES[base].spell, -math.inf))

    def _press(self, bot: Bot, base: int | None, guid: int, now: float) -> list[Intent]:
        self.last = base, self.energy, self.rampage_left, self.rampage_until
        ability = ABILITIES[base or RELENTLESS_STRIKES]
        if base == RAMPAGE:
            # Its three follow-up taps are free once the server accepts the opener.
            if not self.rampage_left:
                self.rampage_left, self.rampage_until = RAMPAGE_TAPS, now + RAMPAGE_WINDOW
                self.energy -= COST
            self.rampage_left -= 1
            if not self.rampage_left:
                self.again[base] = now + 1.5  # until the answer or the cooldown percept
        else:
            if base == WHIRLWIND:
                self.energy -= COST
            if ability.cooldown:
                self.again[base] = now + 1.5
        self.energy = min(1000, self.energy + ability.gain)
        if base != KICK:
            self.cast_at = now + ability.lock
        self.pressed_at = now
        if base is None:
            action = ("attack", {"target": guid})
        else:
            slot = next(s for s, known in bot.abilities.items() if known == base)
            action = ("cast", {"slot": slot, "target": guid})
        return [("face", {"target": guid}), action]
