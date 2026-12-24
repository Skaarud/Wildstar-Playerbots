"""Keep a human party leader's group alive as a Medic, using only the Bot Link view."""

from __future__ import annotations

import math
from typing import NamedTuple

if __package__:
    from .botlink import Bot, flat_distance
    from .link import SLOT_LEVELS, Interrupts, resource
    from .trail import MOVE_RETRY, Follower
else:
    from botlink import Bot, flat_distance
    from link import SLOT_LEVELS, Interrupts, resource
    from trail import MOVE_RETRY, Follower

# Where to stand. The Warrior follows at 4 m, so this stays behind the melee line.
FOLLOW_DISTANCE = 8.0
FOLLOW_OFFSET = 6.0
GUARD_DISTANCE = 3.5  # with a creature on the healer: this near the leader, who can take it back
GUARD_OFFSET = 2.5
HEAL_LEASH = 20.0  # farther from the leader than this, catching up beats all but urgent heals
RESCUE_LEASH = 25.0  # walk to another hurt member this near the leader
RESCUE_DISTANCE = 14.0
RESCUE_OFFSET = 10.0
DAMAGE_RANGE = 13.0
DAMAGE_OFFSET = 11.0
DAMAGE_LEASH = 12.0  # never walk farther than this from the leader to deal damage
MAX_MOVE = 6.0
CHASE_LEASH = 22.0
MAX_HEIGHT_GAP = 3.0
HEAL_HEIGHT_GAP = 8.0
ENGAGEMENT_TTL = 8.0
CAST_TTL = 6.0  # forget an enemy cast whose end was never seen
CLEARANCE = 2.0  # room for hitboxes and movement round creatures that must not be hit

# Shares of full health. Bot Link gives `hp` as a share, for others as well as for the bot.
HEAL_BELOW = 0.90
GROUP_BELOW = 0.80
SINGLE_BELOW = 0.70
URGENT_BELOW = 0.40

RESOURCE_RETRY = 4.0  # out of combat Actuators return at about one per 1.5 s
CHARGE_RETRY = 5.0
FOCUS_SHORT, ACTUATORS_SHORT = 0xA7, 0x33  # CastResult codes behind `no_resource`


class Spell(NamedTuple):
    """An ability at tier one. Shapes are (kind, a, b), measured along the caster's facing:
    cone (reach, full angle), diamond (half diagonal, centre ahead), box (half width, length)."""

    base: int  # Spell4Base, which the action bar reports
    spell4: int  # Spell4, which cooldowns report
    level: int
    shape: tuple[str, float, float]
    busy: float  # seconds until the next press: cast or channel, else global cooldown, plus latency
    actuators: int = 0
    focus: int = 0


# From build 16042's SpellLevel, spells, Spell4Casting and TelegraphDamage tables. The heals start at
# the caster: they need the right position and facing, not a target, and all but Barrier can heal the Medic.
DISCHARGE = Spell(38201, 58832, 1, ("cone", 15, 50), 1.4)
GAMMA_RAYS = Spell(16322, 29874, 1, ("box", 2.1, 20), 1.4, actuators=2)
PARALYTIC_SURGE = Spell(26543, 42352, 1, ("diamond", 11.3, 9.3), 0.8)
MENDING_PROBES = Spell(25530, 41333, 6, ("diamond", 29.9, 0), 1.15, actuators=1, focus=73)
CRISIS_WAVE = Spell(25579, 41382, 6, ("diamond", 21.2, 7), 1.4, actuators=2, focus=152)
EMISSION = Spell(38210, 58841, 6, ("cone", 15, 50), 1.4, focus=15)
TRIAGE = Spell(16336, 29888, 9, ("cone", 30, 20), 1.05, focus=42)
FLASH = Spell(26120, 41926, 10, ("diamond", 34.9, 0), 1.15, actuators=1, focus=80)
BARRIER = Spell(53946, 78081, 14, ("box", 5, 29), 1.15, focus=100)

# In order of preference. Triage takes whoever misses the most health in a thin cone, for Focus alone.
# Emission is cheap and builds the Actuators that Crisis Wave, Flash and Mending Probes spend.
URGENT = (BARRIER, TRIAGE, FLASH, CRISIS_WAVE, EMISSION, MENDING_PROBES)
SEVERAL = (CRISIS_WAVE, FLASH, MENDING_PROBES, EMISSION)
SINGLE = (TRIAGE, CRISIS_WAVE, EMISSION, FLASH, MENDING_PROBES)
TOP_UP = (MENDING_PROBES, EMISSION)

# What to put on a healer's bar first.
BAR = (DISCHARGE, EMISSION, TRIAGE, CRISIS_WAVE, MENDING_PROBES, PARALYTIC_SURGE, FLASH, BARRIER, GAMMA_RAYS)

Intent = tuple[str, dict]


def resource_or(bot: Bot, name: str) -> float:
    points = resource(bot, name)
    return math.inf if points is None else points


def desired_bar(level: int) -> list[int]:
    """The Spell4Base ids for slots 0, 1, ... of a healing Medic's bar at this level."""
    slots = sum(level >= opens for opens in SLOT_LEVELS)
    return [spell.base for spell in BAR if spell.level <= level][:slots]


def _live(unit: dict | None) -> bool:
    # Bot Link sends hp null until it knows the unit's maximum: treat that as unhurt.
    return bool(unit and unit.get("pos") and not unit.get("dead") and _share(unit) > 0)


def _share(unit: dict) -> float:
    share = unit.get("hp")
    return 1.0 if share is None else share


def _live_creature(unit: dict | None) -> bool:
    return _live(unit) and unit.get("kind") == "creature" and unit.get("stance") in ("hostile", "neutral")


def _covers(spell: Spell, origin: list, aim: list, point: list, pad: float = 0.0) -> bool:
    """Whether the spell, cast at origin facing aim, reaches point (`pad` widens the shape)."""
    aim_x, aim_z = aim[0] - origin[0], aim[2] - origin[2]
    length = math.hypot(aim_x, aim_z)
    x, z = point[0] - origin[0], point[2] - origin[2]
    ahead = (x * aim_x + z * aim_z) / length if length else 0.0
    aside = abs(x * aim_z - z * aim_x) / length if length else math.hypot(x, z)
    kind, a, b = spell.shape
    if kind == "cone":
        distance, half = math.hypot(x, z), math.radians(b / 2)
        return distance <= pad or (distance <= a + pad
                                   and aside <= ahead * math.tan(half) + pad / math.cos(half))
    if kind == "diamond":
        return abs(ahead - b) + aside <= a + pad * math.sqrt(2)
    return -pad <= ahead <= b + pad and aside <= a + pad


class Medic(Follower):
    """One healer's decisions, with the shape of tactics.Tactics.

    Call step() once per tick, send its intents in order, and pass every answer
    to result(): refusals are the only sign that Actuators, Focus or charges ran out.
    """

    def __init__(self, interrupts: Interrupts | None = None) -> None:
        super().__init__()
        self.interrupts = interrupts or Interrupts()
        self.world: int | None = None
        self.leader_id: int | None = None
        self.engaged: dict[int, float] = {}
        self.casts: dict[int, tuple[int, float]] = {}  # creature -> its cast in progress, since when
        self.foe: int | None = None
        self.selected = False
        self.destination: list | None = None
        self.move_retry = 0.0
        self.busy_until = -math.inf
        self.builders = 2  # a guess, unless the server tells: Actuators start full
        self.pressed: Spell | None = None
        self.blocked: dict[int, float] = {}  # Spell4Base -> when to try it again
        self.short: list[tuple[int, int, float]] = []  # (Actuators, Focus) that were too much, until when

    def step(self, bot: Bot, leader: dict | None, mode: str, now: float) -> list[Intent]:
        """Decide which movement, healing and combat intents to issue this tick."""
        if bot.dead or self.world != bot.world or any(event[0] == "world" for event in bot.events):
            trail, guid, moved = self.trail, self.trail_guid, self.world != bot.world
            self.__init__(self.interrupts)
            self.world = bot.world
            if bot.dead and not moved:
                self.trail, self.trail_guid = trail, guid
        if (told := resource(bot, "class")) is not None:
            self.builders = told
        self._track(bot, leader, now)
        if bot.dead:
            return []

        if self.destination is not None and flat_distance(bot.pos, self.destination) < 0.4:
            self.destination = None
            self.move_retry = 0.0

        leader_id = leader["guid"] if leader else None
        if self.leader_id != leader_id:
            self.leader_id = leader_id
            self.engaged.clear()
        self._observe(bot, now)

        intents: list[Intent] = []
        anchor = leader if _live(leader) else None
        fighting = anchor is not None and mode in ("assist", "attack")
        if not fighting:
            self.engaged.clear()
        foe = self._target(bot, anchor, now) if fighting else None
        guid = foe["guid"] if foe else None
        if self.foe != guid:
            self.foe = guid
            if self.selected:
                self.selected = False
                return [("target", {"target": None})]

        if not leader or mode not in ("follow", "assist", "attack") or bot.tier == "parked":
            if not leader and mode in ("follow", "assist") and self._grouped(bot) and bot.tier != "parked":
                if now >= self.busy_until:
                    self._follow(bot, 0.0, now, intents)  # to where they were last seen
            else:
                self._stop(intents)
            return intents
        if now < self.busy_until:
            return intents  # moving would break the cast

        party = self._party(bot, leader)
        lowest = party[0][0]
        heal = self._heal(bot, party, now)
        if heal and lowest < URGENT_BELOW:
            self._cast_heal(bot, party, heal, now, intents)
            return intents
        if anchor and flat_distance(bot.pos, anchor["pos"]) > HEAL_LEASH:
            self._keep_up(bot, anchor, now, intents)
            return intents
        caster = self._interruptible(bot, now) if fighting else None
        if caster is not None:
            if self._press(bot, PARALYTIC_SURGE, now, intents, face={"target": caster}, target=caster):
                self.interrupts.claim(bot, bot.units[caster], now)
            return intents
        if heal and lowest < SINGLE_BELOW:
            self._cast_heal(bot, party, heal, now, intents)
            return intents
        if anchor and self._attacked(bot) and flat_distance(bot.pos, anchor["pos"]) > GUARD_DISTANCE \
                and self._same_floor(bot, anchor):
            # Heals make threat. Bring the creature to the leader instead of running from it.
            self._move(bot, anchor["pos"], GUARD_OFFSET, now, intents)
            return intents
        if heal:
            self._cast_heal(bot, party, heal, now, intents)
            return intents
        stray = self._stray(bot, party, anchor)
        if stray:
            self._move(bot, stray["pos"], RESCUE_OFFSET, now, intents)
        elif not (foe and self._assault(bot, anchor, foe, now, intents)):
            self._keep_up(bot, anchor, now, intents)
        return intents

    def result(self, intent: str, result, now: float) -> None:
        """Learn from the answer to an intent of the last step (a botlink.Result)."""
        spell = self.pressed
        if result.ok:
            if intent == "cast":
                self.pressed = None
            return
        if intent not in ("face", "cast", "attack"):
            return
        self.pressed = None
        self.busy_until = now + 0.3
        if intent != "cast" or spell is None:
            return
        why = result["why"] or result.reason
        if why == "no_resource":
            # The code tells which one ran out. Without it, only what costs as much of both is ruled out.
            code = result["code"]
            actuators = 0 if code == FOCUS_SHORT else spell.actuators
            focus = 0 if code == ACTUATORS_SHORT else spell.focus
            if actuators or focus:
                self.short.append((actuators, focus, now + RESOURCE_RETRY))
            if spell is GAMMA_RAYS:
                self.builders = 0
        elif why == "no_charges":
            self.blocked[spell.base] = now + CHARGE_RETRY
        elif why == "cooldown":
            self.blocked[spell.base] = now + 1.5
        elif why in ("prerequisite", "unknown_spell", "empty_slot"):
            self.blocked[spell.base] = now + 30.0

    # -- what is going on ------------------------------------------------------------------------------------

    def _observe(self, bot: Bot, now: float) -> None:
        for event in bot.events:
            kind, *data = event
            if kind in ("leave", "dead", "combat"):
                guid = data[0]
                if kind == "leave" or (kind == "dead" and data[1]) or (kind == "combat" and not data[1]):
                    self.engaged.pop(guid, None)
                    self.casts.pop(guid, None)
            elif kind == "damage":
                guid, hit = data
                attacker = hit.get("by")
                if hit.get("killed"):
                    self.engaged.pop(guid, None)
                elif attacker == self.leader_id and _live_creature(bot.units.get(guid)):
                    self.engaged[guid] = now
                elif guid in (self.leader_id, bot.guid) and _live_creature(bot.units.get(attacker)):
                    self.engaged[attacker] = now
            elif kind == "cast_start":
                guid, cast = data
                if _live_creature(bot.units.get(guid)):
                    self.casts[guid] = cast.get("cast"), now
            elif kind == "cast_end":
                self.casts = {guid: cast for guid, cast in self.casts.items() if cast[0] != data[0]}

        self.engaged = {guid: seen for guid, seen in self.engaged.items()
                        if now - seen <= ENGAGEMENT_TTL and _live_creature(bot.units.get(guid))}
        self.casts = {guid: cast for guid, cast in self.casts.items() if now - cast[1] <= CAST_TTL}
        self.short = [cost for cost in self.short if cost[2] > now]

    def _party(self, bot: Bot, leader: dict) -> list[tuple[float, dict]]:
        """(health share, unit) of the bot, the leader and the group members in view, most hurt first."""
        units = {bot.guid: {"guid": bot.guid, "pos": bot.pos, "hp": bot.hp}, leader["guid"]: leader}
        names = {member["name"].removesuffix(" [bot]") for member in (bot.group or {}).get("members", [])}
        for unit in bot.units.values():
            if unit.get("kind") == "player" and (unit.get("name") or "").removesuffix(" [bot]") in names:
                units.setdefault(unit["guid"], unit)
        return sorted(((_share(unit), unit) for unit in units.values() if unit["guid"] == bot.guid or _live(unit)),
                      key=lambda member: member[0])

    def _attacked(self, bot: Bot) -> bool:
        return any(_live_creature(unit) and unit.get("target") == bot.guid and unit.get("combat") is not False
                   for unit in bot.units.values())

    def _is_engaged(self, bot: Bot, unit: dict, now: float) -> bool:
        # As in tactics.py, and what is already fighting the healer. Never a pull.
        return (unit.get("target") in (self.leader_id, bot.guid) and unit.get("combat") is not False
                or now - self.engaged.get(unit["guid"], -math.inf) <= ENGAGEMENT_TTL)

    def _target(self, bot: Bot, leader: dict, now: float) -> dict | None:
        def eligible(unit: dict | None) -> bool:
            return (_live_creature(unit) and self._is_engaged(bot, unit, now)
                    and self._same_floor(bot, unit)
                    and flat_distance(leader["pos"], unit["pos"]) <= CHASE_LEASH)

        for guid in (leader.get("target"), self.foe):
            if eligible(bot.units.get(guid)):
                return bot.units[guid]
        return min((unit for unit in bot.units.values() if eligible(unit)),
                   key=lambda unit: flat_distance(bot.pos, unit["pos"]), default=None)

    def _interruptible(self, bot: Bot, now: float) -> int | None:
        if not self._ready(bot, PARALYTIC_SURGE, now):
            return None
        for guid in self.casts:
            unit = bot.units.get(guid)
            if (_live_creature(unit) and self._is_engaged(bot, unit, now) and self._same_floor(bot, unit)
                    and flat_distance(bot.pos, unit["pos"]) <= DAMAGE_RANGE
                    and self.interrupts.worth(bot, unit, now) and self._clear(bot, PARALYTIC_SURGE, unit, now)):
                return guid
        return None

    # -- healing ---------------------------------------------------------------------------------------------

    def _heal(self, bot: Bot, party: list, now: float) -> tuple[Spell, dict] | None:
        """The best heal ready now, and the unit to face (the bot itself: no one in particular)."""
        hurt = [unit for share, unit in party if share < HEAL_BELOW]
        if not hurt:
            return None
        lowest, worst = party[0]
        group = [unit for share, unit in party if share < GROUP_BELOW]
        if len(group) > 1 and (lowest >= URGENT_BELOW or party[1][0] < URGENT_BELOW):
            for spell in SEVERAL:
                if self._ready(bot, spell, now):
                    reached, aim = max(((sum(self._reaches(bot, spell, aim, unit) for unit in group), aim)
                                        for aim in group if aim["guid"] != bot.guid), key=lambda choice: choice[0])
                    if reached > 1:
                        return spell, aim
        order = URGENT if lowest < URGENT_BELOW else SINGLE if lowest < SINGLE_BELOW else TOP_UP
        for spell in order:
            if self._ready(bot, spell, now) and self._reaches(bot, spell, worst, worst):
                return spell, worst
        return None

    @staticmethod
    def _reaches(bot: Bot, spell: Spell, aim: dict, unit: dict) -> bool:
        if unit["guid"] == bot.guid:
            return spell is not BARRIER
        return (abs(bot.pos[1] - unit["pos"][1]) <= HEAL_HEIGHT_GAP
                and _covers(spell, bot.pos, aim["pos"], unit["pos"]))

    def _cast_heal(self, bot: Bot, party: list, heal: tuple[Spell, dict], now: float,
                   intents: list[Intent]) -> None:
        spell, aim = heal
        face = {"target": aim["guid"]}
        if aim["guid"] == bot.guid:
            face = None
            other = next((unit for share, unit in party if share < HEAL_BELOW and unit["guid"] != bot.guid
                          and flat_distance(bot.pos, unit["pos"]) > 0.1), None)
            if other and spell is TRIAGE:
                # It takes one unit, whoever misses the most health: turn away to be that one.
                face = {"yaw": math.atan2(other["pos"][0] - bot.pos[0], other["pos"][2] - bot.pos[2])}
            elif other:
                face = {"target": other["guid"]}
        self._press(bot, spell, now, intents, face=face)

    def _stray(self, bot: Bot, party: list, leader: dict | None) -> dict | None:
        """A hurt member to walk to because the heals do not reach."""
        if not leader or not any(spell.base in bot.abilities.values() for spell in URGENT):
            return None
        return next((unit for share, unit in party if share < HEAL_BELOW and unit["guid"] != bot.guid
                     and flat_distance(bot.pos, unit["pos"]) > RESCUE_DISTANCE and self._same_floor(bot, unit)
                     and flat_distance(leader["pos"], unit["pos"]) <= RESCUE_LEASH), None)

    # -- fighting --------------------------------------------------------------------------------------------

    def _assault(self, bot: Bot, leader: dict, foe: dict, now: float, intents: list[Intent]) -> bool:
        """Damage the foe, or step into range near the leader. False: neither is possible."""
        distance = flat_distance(bot.pos, foe["pos"])
        if distance > DAMAGE_RANGE:
            if flat_distance(self._toward(bot, foe["pos"], DAMAGE_OFFSET), leader["pos"]) > DAMAGE_LEASH:
                return False
            self._move(bot, foe["pos"], DAMAGE_OFFSET, now, intents)
            return True
        bar = bot.abilities.values()
        # Actuators are for heals when the bar has heals that need them.
        spends = not any(spell.actuators and spell.base in bar for spell in URGENT)
        for spell in (GAMMA_RAYS, DISCHARGE):
            if spell is GAMMA_RAYS and not (spends and (self.builders >= 2 or DISCHARGE.base not in bar)):
                continue
            if self._ready(bot, spell, now) and self._clear(bot, spell, foe, now):
                if self._press(bot, spell, now, intents, face={"target": foe["guid"]}, target=foe["guid"]):
                    self.builders = 0 if spell is GAMMA_RAYS else min(2, self.builders + 1)
                return True
        if DISCHARGE.base in bar or GAMMA_RAYS.base in bar or not self._clear(bot, DISCHARGE, foe, now):
            return False
        # A bar without a damage ability still has the default attack.
        self._stop(intents)
        if not intents:
            intents.extend((("face", {"target": foe["guid"]}), ("attack", {"target": foe["guid"]})))
            self.selected, self.pressed = True, None
            self.busy_until = now + DISCHARGE.busy
        return True

    def _clear(self, bot: Bot, spell: Spell, foe: dict, now: float) -> bool:
        """Whether the spell would leave alone every creature that is not in the fight."""
        return not any(_live_creature(unit) and unit["guid"] != foe["guid"]
                       and not self._is_engaged(bot, unit, now)
                       and _covers(spell, bot.pos, foe["pos"], unit["pos"], CLEARANCE)
                       for unit in bot.units.values())

    # -- pressing and moving ---------------------------------------------------------------------------------

    def _ready(self, bot: Bot, spell: Spell, now: float) -> bool:
        if spell.actuators > resource_or(bot, "class") or spell.focus > resource_or(bot, "focus"):
            return False
        return (spell.base in bot.abilities.values()
                and max(bot.cooldowns.get(spell.base, -math.inf), bot.cooldowns.get(spell.spell4, -math.inf),
                        self.blocked.get(spell.base, -math.inf)) <= now
                and not any(spell.actuators >= actuators and spell.focus >= focus
                            for actuators, focus, _ in self.short))

    def _press(self, bot: Bot, spell: Spell, now: float, intents: list[Intent],
               face: dict | None = None, target: int | None = None) -> bool:
        self._stop(intents)
        if intents:
            return False  # stand still first, cast next tick
        if face:
            intents.append(("face", face))
        slot = next(slot for slot, base in bot.abilities.items() if base == spell.base)
        intents.append(("cast", {"slot": slot, **({"target": target} if target else {})}))
        self.pressed = spell
        self.busy_until = now + spell.busy
        return True

    @staticmethod
    def _same_floor(bot: Bot, unit: dict) -> bool:
        # A slope is fine, another storey is not.
        gap = abs(bot.pos[1] - unit["pos"][1])
        return gap <= max(MAX_HEIGHT_GAP, flat_distance(bot.pos, unit["pos"]) * 0.5)

    def _beside(self, bot: Bot, leader: dict) -> bool:
        return flat_distance(bot.pos, leader["pos"]) <= FOLLOW_DISTANCE and self._same_floor(bot, leader)

    def _keep_up(self, bot: Bot, leader: dict | None, now: float, intents: list[Intent]) -> None:
        if leader and not self._beside(bot, leader):
            self._follow(bot, FOLLOW_OFFSET, now, intents)
        elif not (leader and self.trailing) or flat_distance(bot.pos, leader["pos"]) <= FOLLOW_OFFSET + 0.5:
            self._stop(intents)  # else let the last hop end

    def _move(self, bot: Bot, pos: list, within: float, now: float, intents: list[Intent]) -> None:
        """One short straight hop towards pos: every walk but the leader's trail."""
        if now < self.move_retry:
            return
        self.destination, self.trailing = self._toward(bot, pos, within), False
        intents.append(("move_to", {"pos": self.destination}))
        self.move_retry = now + MOVE_RETRY

    @staticmethod
    def _toward(bot: Bot, pos: list, within: float) -> list:
        distance = flat_distance(bot.pos, pos)
        fraction = min(MAX_MOVE, distance - within) / distance
        return [a + (b - a) * fraction for a, b in zip(bot.pos, pos)]

    def _stop(self, intents: list[Intent]) -> None:
        if self.destination is not None:
            intents.append(("stop", {}))
            self.destination = None
        self.trailing, self.move_retry = False, 0.0
