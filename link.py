"""What the patched server adds to Bot Link, on top of botlink.py, which stays as upstream wrote it.

A server without the patches sends none of this: the fields then keep their empty values, and code that reads them
does what it did before. `book` is None until the server has said what the bot knows.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

if __package__:
    from .botlink import Bot, Client, Result
else:
    from botlink import Bot, Client, Result

ABILITY_BOOK = 4  # the location of a learned ability in an `item` percept
SHARE_TTL = 290.0  # the server keeps a shared quest's offer for 5 minutes
ANSWER_TIMEOUT = 10.0
MAX_THROTTLED = 5
CLAIM_TTL = 1.5

# The level each action bar slot opens (ActionSlotPrereq), slots 0 to 7.
SLOT_LEVELS = (1, 1, 1, 4, 5, 7, 9, 10)

# What a server without a patch says to its intents.
ABSENT = frozenset({"unknown_intent", "bad_intent", "bad_request"})


def open_slots(level: int) -> int:
    return sum(level >= opens for opens in SLOT_LEVELS)


@dataclass
class LinkBot(Bot):
    cls: str | None = None
    book: set | None = None  # Spell4Base ids it has learned
    resources: dict = field(default_factory=dict)  # focus, endurance, dash, shield, class -> (value, max or None)
    shares: dict = field(default_factory=dict)  # quest offered by a player -> (their guid, when)
    ready_check: int | None = None  # who asks whether the group is ready, until answered
    instance: tuple | None = None  # (portal guid, {difficulties, existing}) waiting for a difficulty

    def state(self, state: dict) -> None:
        super().state(state)
        if "book" in state:
            self.book = set(state["book"] or ())

    def _self(self, me: dict) -> None:
        super()._self(me)
        self.cls = me.get("class", self.cls)
        for name, (value, most) in (me.get("resources") or {}).items():
            self.resources[name] = value, most

    def member(self, character) -> dict | None:
        """A group member as last told: name, and on a patched server level, hp, online, world, zone, pos."""
        return next((m for m in (self.group or {}).get("members", []) if m.get("character") == character), None)

    def _see_world(self, world, pos):
        super()._see_world(world, pos)
        self.in_combat, self.instance = False, None
        self.shares.clear()  # an offer stands in the world it was made in

    def _see_dead(self, guid, dead):
        super()._see_dead(guid, dead)
        if guid == self.guid and dead:
            self.in_combat = False

    def _see_group(self, group):
        before = {m["character"]: m for m in (self.group or {}).get("members", []) if "character" in m}
        if group:
            # What was known of a member stays known until something newer comes.
            members = [{**before.get(m.get("character"), {}), **{k: v for k, v in m.items() if v is not None}}
                       for m in group.get("members", [])]
            group = {**group, "members": members}
        else:
            self.ready_check = None
            self.shares.clear()
        super()._see_group(group)

    def _see_member(self, character, told):
        if (member := self.member(character)) is not None:
            member.update({k: told[k] for k in ("level", "hp", "online") if k in told})

    def _see_member_pos(self, character, told):
        if (member := self.member(character)) is not None:
            member.update({k: told[k] for k in ("world", "zone", "pos") if k in told})

    def _see_resource(self, name, value, most=None):
        self.resources[name] = value, most

    def _see_interrupt_armor(self, guid, armor):
        if guid in self.units:
            self.units[guid]["interrupt_armor"] = armor

    def _see_item(self, item):
        if (item.get("at") or [None])[0] != ABILITY_BOOK:
            super()._see_item(item)
        elif self.book is not None:
            self.book.add(item["item"])

    def _see_quest_shared(self, quest, sharer):
        self.shares[quest] = sharer, time.monotonic()

    def _see_ready_check(self, character):
        self.ready_check = character

    def _see_instance(self, guid, asked):
        self.instance = guid, asked


def resource(bot: Bot, name: str) -> float | None:
    """The bot's points of a resource, or None where the server does not tell."""
    return getattr(bot, "resources", {}).get(name, (None,))[0]


class LinkClient(Client):
    """botlink.Client whose bots are LinkBots, and which can hand an answer to a function instead of waiting."""

    def __init__(self, *args, **kwargs):
        self.asked: dict[tuple, Callable[[Result], None]] = {}
        super().__init__(*args, **kwargs)

    def ask(self, bot: Bot, intent: str, then: Callable[[Result], None], **fields) -> tuple:
        """Sends an intent and returns at once. `then` gets the Result from within a later pump()."""
        key = "result", bot.id, self.do_nowait(bot, intent, **fields)
        self.asked[key] = then
        return key

    def _dispatch(self, m: dict) -> None:
        op = m.get("op")
        if op == "attached":
            bot = LinkBot(id=m["bot"], character=m["character"])
            bot.attached(m)
            self.bots[bot.id] = bot
            if self.on_message:
                self.on_message(m)
            return
        then = self.asked.pop(("result", m.get("bot"), m.get("id")), None) if op == "result" else None
        if then:
            then(Result(m.get("ok", False), m.get("reason"), m))
            return
        super()._dispatch(m)


class Hands:
    """One bot's intents, in order, each sent once the one before is answered. Nothing here blocks: while one bot
    waits for a cast, the others go on. A refusal drops the rest of the batch, as the next tick decides anew.

    allowed(intent) is asked before each send; answered(intent, fields, result) hears every final answer."""

    def __init__(self, client, bot: Bot, allowed: Callable[[str], bool], answered: Callable[..., None]):
        self.client, self.bot, self.allowed, self.answered = client, bot, allowed, answered
        self.queue: list[tuple[str, dict]] = []
        self.key: tuple | None = None
        self.current: tuple[str, dict] | None = None
        self.deadline = 0.0
        self.again: float | None = None
        self.throttled = 0

    @property
    def idle(self) -> bool:
        return self.current is None and not self.queue

    def give(self, actions: list, now: float) -> None:
        self.queue = list(actions)
        self._next(now)

    def poll(self, now: float) -> None:
        """Call every turn: repeats a throttled intent when its wait is over, gives up on one never answered."""
        if self.again is not None and now >= self.again:
            self.again = None
            self._send(now)
        elif self.key and now >= self.deadline:
            self.client.asked.pop(self.key, None)
            self._heard(Result(False, "no_answer", {}))

    def _next(self, now: float) -> None:
        self.current, self.key, self.throttled = None, None, 0
        if self.queue and self.bot.id in self.client.bots and self.allowed(self.queue[0][0]):
            self.current = self.queue.pop(0)
            self._send(now)
        else:
            self.queue = []

    def _send(self, now: float) -> None:
        intent, fields = self.current
        self.deadline = now + ANSWER_TIMEOUT
        self.key = self.client.ask(self.bot, intent, self._heard, **fields)

    def _heard(self, result: Result) -> None:
        now, self.key = time.monotonic(), None
        if result.reason == "throttled" and self.throttled < MAX_THROTTLED:
            self.throttled += 1
            self.again = now + (result["retry_ms"] or 250) / 1000
            return
        self.answered(*self.current, result)
        if not result.ok:
            self.queue = []
        self._next(now)


class Interrupts:
    """Which of our bots is interrupting whom, so that two do not spend theirs on one cast. Share one per party.

    interrupt_armor: -1 cannot be interrupted; each interrupt takes one off, and only the one after the last works.
    One point is worth stripping: a second bot or the player may finish it. More is a boss's, left alone."""

    MAX_ARMOR = 1

    def __init__(self) -> None:
        self.claims: dict[int, dict[str, tuple[int, float]]] = {}  # creature -> bot id -> armor then, when

    def worth(self, bot: Bot, unit: dict, now: float) -> bool:
        armor = unit.get("interrupt_armor") or 0
        if not 0 <= armor <= self.MAX_ARMOR:
            return False
        # A claim made at another armor has landed already.
        others = sum(1 for who, (then, at) in self.claims.get(unit["guid"], {}).items()
                     if who != bot.id and then == armor and now - at < CLAIM_TTL)
        return others <= armor

    def claim(self, bot: Bot, unit: dict, now: float) -> None:
        self.claims = {guid: kept for guid, bots in self.claims.items()
                       if (kept := {who: c for who, c in bots.items() if now - c[1] < CLAIM_TTL})}
        self.claims.setdefault(unit["guid"], {})[bot.id] = unit.get("interrupt_armor") or 0, now


class AbilityBar:
    """Keeps the class's abilities on the action bar. `desired(level)` lists them for slots 0, 1, ..."""

    RETRY, TRIES = 10.0, 3

    def __init__(self, desired: Callable[[int], list[int]]):
        self.desired = desired
        self.supported = True
        self.wish: tuple | None = None
        self.tries, self.retry_at, self.locked = 0, 0.0, 0

    def step(self, bot: Bot, now: float) -> list[tuple[str, dict]]:
        book = getattr(bot, "book", None)
        if not (self.supported and book) or bot.in_combat or bot.dead or bot.tier == "parked":
            return []
        wish = bot.level, frozenset(book)
        if wish != self.wish:
            self.wish, self.tries, self.retry_at, self.locked = wish, 0, 0.0, 0
        slots = open_slots(bot.level) - self.locked
        wanted = [a for a in self.desired(bot.level) if a in book][:slots]
        now_on = [a for slot, a in sorted(bot.abilities.items()) if slot < len(SLOT_LEVELS)]
        if not wanted or set(wanted) <= set(now_on) or self.tries >= self.TRIES or now < self.retry_at:
            return []
        # A slot left out is emptied: what the list does not fill keeps what was there.
        wanted += [a for a in dict.fromkeys(now_on) if a in book and a not in wanted][:max(0, slots - len(wanted))]
        self.tries += 1
        self.retry_at = now + self.RETRY
        return [("set_abilities", {"slots": {str(slot): a for slot, a in enumerate(wanted)}})]

    def result(self, result: Result, now: float) -> str | None:
        """Learns from the answer; a line for the player, if there is one worth it."""
        if result.ok:
            return "Ability bar set."
        why = result["why"] or result.reason
        if result.reason in ABSENT:
            self.supported = False
        elif why in ("in_combat", "dead", "casting", "loading", "parked", "throttled"):
            self.tries -= 1  # not the bar's fault
        elif why == "slot_locked":
            self.locked += 1  # fewer slots than the tables say
            self.retry_at = now
        elif why != "no_answer":
            self.tries = self.TRIES  # the same bar would be refused again
            return f"The server refused the ability bar: {why}."
        return None
