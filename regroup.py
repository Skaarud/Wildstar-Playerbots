"""Bring the companion to its leader by the server's teleport: when asked, or when walking cannot get it there."""

from __future__ import annotations

if __package__:
    from .botlink import Bot, Result, flat_distance
    from .link import ABSENT
else:
    from botlink import Bot, Result, flat_distance
    from link import ABSENT

FAR = 60.0  # metres to an unseen leader beyond which walking is given up
PATIENCE = 4.0  # seconds a reason must last
LOST_PATIENCE = 8.0  # ... when all that is known is that the trail ends here: the leader may come back into view
COOLDOWN = 30.0  # the server's own
SOON = 5.0
BLOCKED, MAX_BLOCKED = 60.0, 300.0
SETTLE = 3.0  # hold still until the teleport shows, at most this long
ASKED_FOR = 90.0  # how long a refused `come` keeps trying

SHORTLY = frozenset({"leader_loading", "loading", "casting", "in_combat", "dead", "parked", "pending", "throttled",
                     "no_answer"})
WORDS = {
    "in_combat": "it is in combat", "dead": "it is dead", "leader_loading": "you are between worlds",
    "leader_offline": "you are offline", "leader_is_bot": "the group is led by a bot", "no_group": "it is in no group",
    "full": "the instance is full", "not_in_group": "you are in a place of your own, such as a house or a match",
    "different_saved_instance": "it is saved to another instance", "on_taxi": "it is on a taxi",
    "cooldown": "it has only just been brought", "casting": "it is casting", "no_answer": "the server did not answer",
}


class Regroup:
    """Call step once per tick with the group's leader (None: not in view) and what the group list says of them."""

    def __init__(self) -> None:
        self.auto = True
        self.supported = True
        self.notice: str | None = None
        self.asked_until: float | None = None  # a `come` still to be carried out
        self.why: str | None = None
        self.since = 0.0
        self.not_before = 0.0  # the server's cooldown
        self.retry_at = 0.0  # after a refusal
        self.blocked = 0
        self.told: str | None = None
        self.place = None  # the leader's world when it was last refused
        self.moving_until: float | None = None

    def ask(self, now: float) -> None:
        """The player said `come`."""
        self.asked_until = now + ASKED_FOR
        self.retry_at, self.blocked, self.told = 0.0, 0, None

    def take_notice(self) -> str | None:
        notice, self.notice = self.notice, None
        return notice

    def cancel(self) -> None:
        self.asked_until = self.why = None

    def reason(self, bot: Bot, leader: dict | None, member: dict | None, trail: str | None) -> str | None:
        """Why the bot will not get to its leader on foot, or None. `trail` is trail.Trail.status."""
        if leader is None and member:
            if member.get("online") is False:
                return None
            if member.get("world") is not None and member["world"] != bot.world:
                return "world"
            if member.get("pos") and flat_distance(bot.pos, member["pos"]) > FAR:
                return "far"
        return "trail" if trail in ("far", "height", "jumped") else "lost" if trail == "waiting" and not leader else None

    def step(self, bot: Bot, leader: dict | None, member: dict | None, trail: str | None, mode: str,
             now: float) -> list[tuple[str, dict]]:
        """The regroup intent when it is time for one. member: the leader's entry in the group, None: no group."""
        place = (member or {}).get("world")
        if place != self.place:
            self.place, self.retry_at, self.blocked, self.told = place, 0.0, 0, None
        if self.asked_until is not None and (now > self.asked_until or member is None):
            self.asked_until = None
        why = None
        if self.auto and member and mode in ("follow", "assist") and not bot.dead and not bot.in_combat:
            why = self.reason(bot, leader, member, trail)
        if why is None or self.why is None:
            self.since = now
        self.why = why
        patience = LOST_PATIENCE if why == "lost" else PATIENCE
        due = self.asked_until is not None or why is not None and now - self.since >= patience
        if (not due or not self.supported or bot.dead or bot.in_combat or bot.tier == "parked"
                or self.moving_until is not None or now < max(self.not_before, self.retry_at)):
            return []
        self.retry_at = now + SOON  # until the answer is in
        return [("regroup", {})]

    def result(self, result: Result, now: float) -> None:
        asked = self.asked_until is not None
        if result.ok:
            self.asked_until = self.why = self.told = None
            self.blocked, self.not_before, self.moving_until = 0, now + COOLDOWN, now + SETTLE
            self.notice = "Coming to you."
            return
        why = result.reason or "other"
        if why in ABSENT:
            self.supported, self.asked_until = False, None
            if asked:
                self.notice = "This server cannot bring the companion to you (regroup patch not installed)."
            return
        if why == "cooldown":
            self.not_before = now + (result["retry_ms"] or COOLDOWN * 1000) / 1000
            wait = f", trying again in {self.not_before - now:.0f} s"
        elif why in SHORTLY:
            self.retry_at, wait = now + SOON, ", trying again shortly"
        else:
            self.asked_until = None
            self.retry_at = now + min(BLOCKED * 2 ** self.blocked, MAX_BLOCKED)
            self.blocked += 1
            wait = ""
        if why != self.told and (asked or not wait):
            self.told = why
            self.notice = f"Cannot come to you: {WORDS.get(why, why)}{wait}."

    def settling(self, bot: Bot, now: float) -> bool:
        """Whether the teleport is still on its way: walking now would start from the wrong place."""
        if self.moving_until is None:
            return False
        if now >= self.moving_until or any(e[0] == "world" or e[0] == "pos" and e[1] == bot.guid for e in bot.events):
            self.moving_until = None
            return False
        return True
