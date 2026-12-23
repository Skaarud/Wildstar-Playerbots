"""Opt-in quest coordination: the companion keeps its own quest log in step where the leader stands.

It takes what a giver beside the leader offers, hands in finished quests to a receiver beside the leader, and does
the talking and using its own objectives need within a few metres of the leader. It never looks for anything
farther away and never attacks.
"""

from __future__ import annotations

from botlink import Bot, flat_distance
from quests import TALKS, Intent, Quests

NPC_RANGE = 6.0  # metres from the leader to a giver or receiver
STEP_RANGE = 10.0  # ... to a unit of the bot's own objective
NPC_DWELL = 2.0  # seconds the leader stays beside an NPC first
STEP_DWELL = 4.0  # ... beside an objective: the leader gets the first go at it
LEASH = 15.0  # farther from the leader than this the bot catches up first
MAX_HEIGHT_GAP = 3.0
TALK_REACH = 4.0
HOP, HOP_RETRY, MAX_HOPS = 4.0, 0.85, 8
ANSWER_WAIT = 1.5  # Client.do has waited for the server already: this is for the percepts
GREETED_FOR = 60.0
COOL_OFF, STEP_COOL_OFF, SPENT = 60.0, 15.0, 300.0
MAX_TRIES = 3


class AutoQuest:
    """Call `step` once per tick. None: nothing to do, let the tactics move. A list: send this instead (an empty
    one means hold still). One quest intent per tick; whether it worked is read from the percepts."""

    def __init__(self, quests: Quests):
        self.quests = quests
        self.on = False
        self.forget()

    def forget(self) -> None:
        self.world: int | None = None
        self.near: dict[int, float] = {}  # unit -> since when it is near the leader
        self.greeted: dict[int, float] = {}
        self.tries: dict[tuple, tuple[int, float, tuple]] = {}  # key -> refusals, not before, what the bot was
        self.pending: dict | None = None
        self.hops: tuple[int, int, float] = (0, 0, 0.0)  # unit, hops made, next one
        self.told: set = set()

    def command(self, bot: Bot, arg: str) -> None:
        if arg in ("on", "off"):
            self.forget()
            self.on = arg == "on"
        elif arg != "status":
            self.quests._status(bot, "Usage: autoquest on | off | status")
            return
        text = f"Autoquest is {'on' if self.on else 'off'}."
        if self.on and not self.quests.offer_data_loaded:
            text += " The extracted creature tables are missing, so it cannot know any giver or receiver."
        given_up = [k for k, (count, _, _) in self.tries.items() if count >= MAX_TRIES and k[0] in ("accept", "turnin")]
        if given_up:
            text += " Refused, left to you: " + ", ".join(f"{k[0]} {self.quests._label(k[1])}" for k in given_up) + "."
        self.quests._status(bot, text)

    # -- what was refused ------------------------------------------------------------------------------------

    @staticmethod
    def _standing(bot: Bot) -> tuple:
        return bot.level, len(bot.completed)

    def _open(self, bot: Bot, key: tuple, now: float) -> bool:
        count, until, standing = self.tries.get(key, (0, 0.0, ()))
        # Out of tries: again only once the bot has a new level or another quest behind it.
        return now >= until and (count < MAX_TRIES or standing != self._standing(bot))

    def _refused(self, bot: Bot, key: tuple, now: float, wait: float = COOL_OFF) -> None:
        count = min(self.tries.get(key, (0,))[0] + 1, MAX_TRIES)
        self.tries[key] = count, now + wait * 2 ** (count - 1), self._standing(bot)

    def wants(self, bot: Bot, quest_id: int, now: float) -> bool:
        """Whether to take a quest offered to the bot: also the test for an offer that needs no giver, such as a
        quest the leader shares, once Bot Link can carry one."""
        return self.on and self.quests._available(bot, quest_id) and self._open(bot, ("accept", quest_id), now)

    def _settle(self, bot: Bot, now: float) -> bool:
        """Reads the outcome of the last intent. True while it is still awaited."""
        p = self.pending
        if not p:
            return False
        quest, key = p["quest"], p["key"]
        if key[0] == "accept":
            done = quest in bot.quests or quest in bot.completed
        elif key[0] == "turnin":
            done = quest not in bot.quests
        else:
            done = bot.quests.get(quest) != p["before"]
        if done:
            self.tries.pop(key, None)
            if key[0] == "step":
                self.tries["used", p["unit"]] = 0, now + SPENT, ()  # a unit counts once
        elif now < p["until"]:
            return True
        else:
            self._refused(bot, key, now, STEP_COOL_OFF if key[0] == "step" else COOL_OFF)
            if key[0] == "step":
                self._refused(bot, ("used", p["unit"]), now)
            else:
                self.quests._status(bot, f"Autoquest: no luck with {key[0]} {self.quests._label(quest)}. "
                                         "Prerequisites or reach may be missing.")
        self.pending = None
        return False

    # -- one tick --------------------------------------------------------------------------------------------

    def step(self, bot: Bot, leader: dict | None, now: float) -> list[Intent] | None:
        if not self.on:
            return None
        if self.world != bot.world:
            self.forget()
            self.world = bot.world
        waiting = self._settle(bot, now)
        if (not leader or not leader.get("pos") or leader.get("dead") or leader.get("combat") or bot.dead
                or bot.in_combat or flat_distance(bot.pos, leader["pos"]) > LEASH):
            self.near.clear()
            return None
        if waiting:
            return []

        units = sorted((u for u in bot.units.values() if u.get("id") and u.get("pos") and not u.get("dead")
                        and flat_distance(u["pos"], leader["pos"]) <= STEP_RANGE
                        and abs(u["pos"][1] - leader["pos"][1]) <= MAX_HEIGHT_GAP),
                       key=lambda u: flat_distance(u["pos"], leader["pos"]))
        beside = [u for u in units if flat_distance(u["pos"], leader["pos"]) <= NPC_RANGE
                  and u.get("stance") != "hostile"]
        # A dwell is counted per range, so walking from 9 m to 5 m starts the shorter one afresh.
        ranges = {("npc", u["guid"]) for u in beside} | {("step", u["guid"]) for u in units}
        self.near = {key: self.near.get(key, now) for key in ranges}
        stayed = [u for u in beside if now - self.near["npc", u["guid"]] >= NPC_DWELL
                  and self._open(bot, ("unit", u["guid"]), now)]
        for work in (lambda: self._turn_in(bot, stayed, now), lambda: self._accept(bot, beside, stayed, now),
                     lambda: self._objective(bot, units, now)):
            actions = work()
            if actions is not None:
                return actions
        return None

    def _turn_in(self, bot: Bot, stayed: list, now: float) -> list[Intent] | None:
        for unit in stayed:
            for quest_id in self.quests.receives.get(unit["id"], ()):
                key = "turnin", quest_id
                if bot.quests.get(quest_id, {}).get("state") == "achieved" and self._open(bot, key, now):
                    ready = self._meet(bot, unit, now)
                    if ready is not None:
                        return ready
                    self._await(bot, key, quest_id, unit, now + ANSWER_WAIT)
                    return self.quests.turn_in(bot, quest_id)
        return None

    def _accept(self, bot: Bot, beside: list, stayed: list, now: float) -> list[Intent] | None:
        offered = {q for u in beside for q in self.quests.offers.get(u["id"], ()) if self.quests._available(bot, q)}
        rivals = self.quests.rivals(offered)
        if rivals and rivals not in self.told and stayed:
            self.told.add(frozenset(rivals))
            self.quests._status(bot, "Autoquest: these shut each other out, choose with quest ID: "
                                     + ", ".join(self.quests._label(q) for q in sorted(rivals)) + ".")
        for unit in stayed:
            for quest_id in self.quests.offers.get(unit["id"], ()):
                if quest_id not in rivals and self.wants(bot, quest_id, now):
                    ready = self._meet(bot, unit, now)
                    if ready is not None:
                        return ready
                    self._await(bot, ("accept", quest_id), quest_id, unit, now + ANSWER_WAIT)
                    return self.quests._accept(bot, quest_id)
        return None

    def _objective(self, bot: Bot, units: list, now: float) -> list[Intent] | None:
        units = [u for u in units if now - self.near["step", u["guid"]] >= STEP_DWELL
                 and all(self._open(bot, (k, u["guid"]), now) for k in ("unit", "used"))]
        if not units:
            return None
        for quest_id, quest in sorted(bot.quests.items()):
            if quest.get("state") != "accepted":
                continue
            for index, task, _, is_open in self.quests.steps(bot, quest_id):
                key = "step", quest_id, index
                if not is_open or not self._open(bot, key, now):
                    continue
                targets = self.quests.targets(task)
                for unit in units:
                    intent = unit["id"] in targets and self._how(task, unit)
                    if not intent:
                        continue
                    seconds, reach = self.quests.usable.get(unit["id"], (0.0, 0.0))
                    if intent == "interact":
                        seconds, reach = 0.0, 0.0
                    closer = self._approach(bot, unit, min(max(reach - 0.5, 1.5), TALK_REACH) if reach else 3.0, now)
                    if closer is not None:
                        return closer
                    self._await(bot, key, quest_id, unit, now + seconds + ANSWER_WAIT)
                    self.quests._status(bot, f"Autoquest: {intent} {unit.get('name') or unit['guid']} for "
                                             f"{self.quests._label(quest_id)}.")
                    action = intent, {"target": unit["guid"]}
                    # Walking on would break the activation's cast.
                    return [("stop", {}), action] if intent == "activate" else [action]
        return None

    def _how(self, task: dict, unit: dict) -> str | None:
        """The intent that counts for a talk or use objective (ObjectiveRules.unit_names?), None for the rest."""
        kind, stance = task.get("type"), unit.get("stance")
        if kind in TALKS:
            return "interact" if stance != "hostile" else None
        if kind not in (5, 9, 10, 12, 14, 21, 23, 28, 32):
            return None
        if unit["id"] in self.quests.usable:
            # These three types also name creatures to defeat: a hostile one is that.
            fight = kind in (5, 21, 32) and unit.get("kind") == "creature" and stance == "hostile"
            return None if fight else "activate"
        # ActivateEntity also counts talking, when the row names this unit or it is plainly a friend.
        if kind == 5 and (stance == "friendly" or stance != "hostile" and task.get("data") == unit["id"]):
            return "interact"
        return None

    # -- getting there ---------------------------------------------------------------------------------------

    def _await(self, bot: Bot, key: tuple, quest_id: int, unit: dict, until: float) -> None:
        held = bot.quests.get(quest_id)
        before = held and {**held, "objectives": dict(held.get("objectives", {}))}
        self.pending = {"key": key, "quest": quest_id, "unit": unit["guid"], "until": until, "before": before}

    def _meet(self, bot: Bot, unit: dict, now: float) -> list[Intent] | None:
        """Walks up to an NPC and greets it once, as a player does. None once that is done."""
        closer = self._approach(bot, unit, TALK_REACH, now)
        if closer is not None:
            return closer
        if now < self.greeted.get(unit["guid"], 0.0):
            return None
        self.greeted[unit["guid"]] = now + GREETED_FOR
        return [("interact", {"target": unit["guid"]})]

    def _approach(self, bot: Bot, unit: dict, reach: float, now: float) -> list[Intent] | None:
        distance = flat_distance(bot.pos, unit["pos"])
        guid, made, again = self.hops
        if distance <= reach:
            self.hops = (0, 0, 0.0)
            return None
        if guid != unit["guid"]:
            made, again = 0, 0.0
        if now < again:
            return []
        if made >= MAX_HOPS:
            self.hops = (0, 0, 0.0)
            self._refused(bot, ("unit", unit["guid"]), now)
            return []
        self.hops = unit["guid"], made + 1, now + HOP_RETRY
        share = min(HOP, distance - reach * 0.75) / distance
        return [("move_to", {"pos": [a + (b - a) * share for a, b in zip(bot.pos, unit["pos"])]})]
