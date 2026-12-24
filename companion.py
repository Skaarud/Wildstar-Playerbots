"""Persistent companions controlled by an exact-name party leader."""
import argparse
import getpass
import os
from pathlib import Path
import queue
import sys
import threading
import time

from botlink import flat_distance
from link import AbilityBar, Hands, Interrupts, LinkClient, SHARE_TTL
import medic
from questguide import AutoQuest
from quests import Quests
from regroup import Regroup
from tactics import Tactics
from telegraphs import Tables
import warrior

HELP = """Commands here, by leader whisper, or in party chat after the word buddy:
  status | assist | follow | stay | nearby | mark NAME_OR_GUID | unmark
  attack (explicit pull) | find TITLE | quests | quest [ID] | turnin ID [reward]
  itemquest [ID] | talk | activate | portal | revive | loot | help
  come (teleport to you) | autocome on|off|status (come when left behind)
  autoquest on|off|status | where (next steps) | sync (quests to compare)
  With several companions a class name first reaches one: medic stay
  Use quit in this console to log out."""

TICK = 0.30
CLASSES = ("warrior", "medic")
# What may be sent without the leader in view.
ALONE = frozenset({"stop", "target", "accept_invite", "resurrect", "regroup", "set_abilities", "accept_share", "ready",
                   "leave_group"})
ANYONE = frozenset({"any", "anyone", "*"})  # as a leader name: whoever invites leads
GONE = 30.0  # seconds an offline leader keeps the group while another of the names may lead


def choose(client, faction, name, cls="warrior"):
    roster = client.request("list")["bots"]
    matches = [r for r in roster if r["faction"] == faction and r["class"] == cls
               and (not name or r["character"] == name.removesuffix(" [bot]"))]
    if len(matches) > 1:
        raise SystemExit("Choose --bot from " + ", ".join(r["character"] for r in matches))
    if matches:
        if matches[0]["online"]:
            raise SystemExit("Companion already online. Wait for logout before retrying.")
        return matches[0]["character"]
    if name:
        raise SystemExit(f"No {cls.title()} with this name and faction on your bot account.")
    result = client.request("create", bots=[{"class": cls, "faction": faction}])["results"][0]
    if not result["ok"]:
        raise SystemExit(f"Creation refused: {result}")
    return result["character"]


class Pilot:
    def __init__(self, bot, names, quests, tables=None, cls="warrior", interrupts=None, party=False):
        """names: who may lead, one name or several. name is the one who does, or did last."""
        self.bot, self.quests, self.cls, self.party = bot, quests, cls, party
        self.names = (names,) if isinstance(names, str) else tuple(names)
        self.anyone = not self.names or any(n.lower() in ANYONE for n in self.names)
        if self.anyone:
            self.names = ("anyone",)
        self.name = self.names[0]
        self.mode, self.mark = "assist", None
        if cls == "medic":
            self.tactics = medic.Medic(interrupts)
            self.bar = AbilityBar(medic.desired_bar)
        else:
            self.tactics = Tactics(tables, warrior.Warrior(interrupts=interrupts))
            self.bar = AbilityBar(warrior.desired_bar)
        self.auto = AutoQuest(quests)
        self.regroup = Regroup()
        self.status = None
        self.leader_guid = None
        self.gone_since = None
        self.portal = None  # the instance portal the player sent it through
        self.inbox = queue.SimpleQueue()

    def say(self, *text):
        """A line for the player; with several companions, whose it is."""
        print(*([f"[{self.cls}]"] if self.party else []), *text, flush=True)

    def member(self):
        """The group's entry for its leader, if that is one of ours, in view or not."""
        group = self.bot.group or {}
        found = next((m for m in group.get("members", [])
                      if m["character"] == group["leader"] and (
                          m["name"] in self.names or self.anyone and not m["name"].endswith(" [bot]"))), None)
        if found and found["name"] != self.name:
            self.name, self.leader_guid = found["name"], None
        return found

    def leader(self):
        if not self.member():
            return None
        found = next((dict(u) for u in self.bot.units.values()
                      if u["kind"] == "player" and u.get("name") == self.name), None)
        if found:
            self.leader_guid = found["guid"]
        return found

    def select(self, leader):
        if self.mark not in self.bot.units:
            self.mark = None
        if self.mark is not None:
            leader["target"] = self.mark
        self.bot.leader_target = leader.get("target")

    def command(self, line, leader, now=None):
        b = self.bot
        cmd, _, arg = line.strip().partition(" ")
        cmd = cmd.lower()
        if cmd == "help":
            print(HELP)
        elif cmd == "status":
            self.say(self.status, self.mode, b.character, b.level, b.xp, b.hp, b.world, b.pos, b.quests)
        elif cmd == "revive" and b.dead:
            return [("resurrect", {})]
        elif cmd == "autoquest":
            self.auto.command(b, arg.strip().lower() or "status")
        elif cmd in ("where", "sync", "quests"):
            return self.quests.command(b, line.strip().lower())
        elif cmd == "come":
            if b.dead:
                self.say("Revive the companion first.")
            elif not self.member():
                self.say("Invite the companion to your group first.")
            elif not self.regroup.supported:
                self.say("This server cannot bring the companion to you (regroup patch not installed).")
            else:
                self.regroup.ask(time.monotonic() if now is None else now)
                if b.in_combat:
                    self.say("It is in combat and comes when that is over.")
        elif cmd == "autocome":
            arg = arg.strip().lower() or "status"
            if arg in ("on", "off"):
                self.regroup.auto = arg == "on"
                self.regroup.cancel()
            elif arg != "status":
                self.say("Usage: autocome on | off | status")
                return []
            self.say(f"Autocome is {'on' if self.regroup.auto else 'off'}."
                     + ("" if self.regroup.supported else " This server cannot do it."))
        elif cmd == "stay":
            self.mode, self.mark = cmd, None
            self.regroup.cancel()
            return [("stop", {}), ("target", {"target": None})]
        elif cmd in ("assist", "follow") and self.member() and not b.dead:
            self.mode = cmd  # also out of view: it walks the trail or is brought
        elif not leader or b.dead:
            self.say("Waiting for your party leader in sight and a living companion.")
        elif cmd == "attack":
            if not b.leader_target:
                self.say("Mark a creature first.")
            else:
                self.mode = cmd
        elif cmd == "find" and arg.strip():
            needle = arg.strip().casefold()
            hits = [self.quests._label(q) for q in self.quests.definitions
                    if needle in self.quests._label(q).casefold() and q <= 32767]
            print(*hits[:16] or ["No quest titles matched."], sep="\n")
        elif cmd in ("nearby", "mark"):
            units = sorted((u for u in b.units.values() if u.get("pos") and
                            u["kind"] in ("creature", "node", "object")),
                           key=lambda u: flat_distance(b.pos, u["pos"]))
            if cmd == "nearby":
                for u in units[:15]:
                    print(u["guid"], u.get("name"), u.get("stance"), round(flat_distance(b.pos, u["pos"])), "m")
            else:
                found = next((u for u in units if str(u["guid"]) == arg or
                              (u.get("name") or "").casefold() == arg.strip().casefold() and arg.strip()), None)
                if self.mode == "attack":
                    self.mode = "assist"
                self.mark = found["guid"] if found else None
                self.say("Marked", self.mark, found.get("name") if found else "no match")
        elif cmd == "unmark":
            self.mark = None
            if self.mode == "attack":
                self.mode = "assist"
        elif cmd == "portal":
            if self.mark is None:
                self.say("Mark the portal first.")
            else:
                self.portal = self.mark
                return [("stop", {}), ("interact", {"target": self.mark, "as": "portal"})]
        elif cmd == "loot":
            return [("loot", {})]
        elif cmd in ("quest", "turnin", "talk", "activate", "itemquest"):
            return self.quests.command(b, line.strip().lower())
        else:
            print(HELP)
        return []

    def coordinate(self, leader, actions, now):
        """Autoquest may replace the tactics' walking, never their fighting or looting."""
        if (self.mode not in ("assist", "follow") or getattr(self.tactics, "foe", None) is not None
                or any(a[0] not in ("move_to", "stop") for a in actions)):
            return actions
        plan = self.auto.step(self.bot, leader, now)
        if plan is None:
            return actions
        stop = [a for a in actions if a[0] == "stop" and a not in plan]
        return stop + plan

    def heard(self, line):
        """Puts a command in the inbox, unless its first word names another companion's class."""
        first, _, rest = line.strip().partition(" ")
        if first.lower() in CLASSES:
            if first.lower() != self.cls:
                return
            line = rest
        if line.strip():
            self.inbox.put(line.strip())

    def requests(self):
        """Answers to what the group asks of the bot: a ready check, a portal's dialog, a shared quest."""
        b = self.bot
        if getattr(b, "ready_check", None) is not None:
            b.ready_check = None
            return [("ready", {"ready": not b.dead})]
        if getattr(b, "instance", None):
            (guid, asked), b.instance = b.instance, None
            if guid == self.portal:
                self.portal = None
                modes = asked.get("difficulties") or ["normal"]
                mode = asked.get("existing") or ("normal" if "normal" in modes else modes[0])
                return [("enter_instance", {"difficulty": mode})]
        if b.dead or not getattr(b, "shares", None):
            return []
        quest, (sharer, at) = next(iter(b.shares.items()))
        del b.shares[quest]
        if time.monotonic() - at > SHARE_TTL:
            return []
        why = None
        if not self.member() or sharer != self.leader_guid:
            why = "only its leader's quests"
        elif quest in b.quests:
            why = "already held"
        elif self.auto.on and not self.auto.wants(b, quest, time.monotonic()):
            why = self.quests.why_not(b, quest) or "refused before"
        if why:
            self.say(f"Left the shared quest {self.quests._label(quest)}: {why}.")
        return [("accept_share", {"quest": quest, "accept": why is None})]

    def answered(self, intent, fields, result):
        """Every intent's answer, for whoever decided on it."""
        now, notice = time.monotonic(), None
        self.tactics.result(intent, result, now)
        if intent == "regroup":
            self.regroup.result(result, now)
            if result.ok:
                self.tactics.arrived()
            notice = self.regroup.take_notice()
        elif intent == "set_abilities":
            notice = self.bar.result(result, now)
        elif intent == "accept_share":
            if fields["accept"]:
                label = self.quests._label(fields["quest"])
                notice = (f"Took the shared quest {label}." if result.ok
                          else f"Could not take the shared quest {label}: {result.reason}.")
        elif not result.ok:
            notice = f"{intent} {result.reason}"
        if notice:
            self.say(notice)

    def allowed(self, intent):
        """Whether to send this now: the leader may have left while the bot waited for an answer."""
        return bool(intent in ALONE or self.leader() or intent == "move_to" and self.tactics.may_trail(self.bot))

    def step(self, now):
        b = self.bot
        if any(e[0] in ("world", "group") for e in b.events):
            self.mark = None
            if self.mode == "attack":
                self.mode = "assist"
        leader = self.leader()
        member = self.member()
        status = ("Grouped and in sight" if leader else
                  "Waiting for " + (self.name if member else " or ".join(self.names)))
        if status != self.status:
            self.say(status)
            self.status = status
        if not leader:
            self.mark = None
            if self.mode == "attack":
                self.mode = "assist"
        for channel, msg in b.heard:
            if member and msg["from"] == self.name and (channel == "whisper" or
                    (channel == "party" and msg["text"].startswith(("!", "buddy ")))):
                self.heard(msg["text"].removeprefix("!").removeprefix("buddy "))
        b.heard.clear()
        if b.tier == "parked":
            if self.mode == "attack":
                self.mode, self.mark = "assist", None
            return [a for a in self.tactics.step(b, None, "stay", now) if a[0] == "stop"]
        if b.invited_by:
            inviter, b.invited_by = b.invited_by, None
            return [("accept_invite", {"accept": self.anyone or inviter in self.names})]
        if (self.anyone or len(self.names) > 1) and member and member.get("online") is False:
            # The group outlives its leader's logout and would keep the player's next character from inviting.
            self.gone_since = self.gone_since or now
            if now - self.gone_since >= GONE:
                self.gone_since = None
                self.say(f"{self.name} went offline: leaving the group, so that {' or '.join(self.names)} can invite.")
                return [("leave_group", {})]
        else:
            self.gone_since = None
        moving = self.regroup.moving_until is not None
        if self.regroup.settling(b, now):
            return []
        if moving:
            self.tactics.arrived()
        if asked := self.requests():
            return asked
        if leader:
            self.select(leader)
        if not self.inbox.empty():
            line = self.inbox.get()
            actions = self.command(line, leader, now)
            if actions:
                return actions
            if leader:
                self.select(leader)
        if self.mode == "attack" and leader:
            foe = b.units.get(leader.get("target"), {})
            if foe.get("dead") or not foe.get("hp"):
                self.mode, self.mark = "assist", None
        if self.tactics.foe is None:
            idle = self.regroup.step(b, leader, member, self.tactics.trail.status, self.mode, now)
            if not idle and self.mode != "stay":
                idle = self.bar.step(b, now)
            if idle:
                stop = [("stop", {})] if self.tactics.destination is not None else []
                self.tactics.destination = None
                self.tactics.move_retry = 0.0
                return stop + idle
        actions = self.tactics.step(b, leader, self.mode, now)
        if notice := self.tactics.take_notice():
            self.say(notice)
        return self.coordinate(leader, actions, now)


def run(client, pilots):
    done = threading.Event()

    def console():
        for line in sys.stdin:
            if line.strip() == "quit":
                done.set()
                return
            for pilot in pilots:
                pilot.heard(line)

    threading.Thread(target=console, daemon=True).start()
    print(HELP, flush=True)
    crew = [[pilot, Hands(client, pilot.bot, pilot.allowed, pilot.answered), 0.0] for pilot in pilots]
    while crew and not done.is_set():
        client.pump(0.05)
        for one in list(crew):
            pilot, hands, due = one
            now = time.monotonic()
            if pilot.bot.id not in client.bots:
                pilot.say("The companion left the game.")
                crew.remove(one)
                continue
            hands.poll(now)
            if not hands.idle or now < due:
                continue
            one[2] = now + TICK
            for e in pilot.bot.events:
                if e[0] in ("quest", "objective", "xp", "level", "world", "group"):
                    pilot.say(*e)
            actions = pilot.step(now)
            pilot.bot.events.clear()
            hands.give(actions, now)


def split(values):
    """The names or classes of an option given several times, or with commas."""
    return list(dict.fromkeys(" ".join(part.split()) for value in values or () for part in value.split(",") if part.strip()))


def crew_names(client, faction, classes, wanted):
    """The character for each class, from the names asked for with --bot."""
    if len(classes) == 1 and len(wanted) <= 1:
        return [choose(client, faction, wanted[0] if wanted else None, classes[0])]
    roster = {r["character"]: r["class"] for r in client.request("list")["bots"]} if wanted else {}
    named = {}
    for name in wanted:
        cls = roster.get(name.removesuffix(" [bot]"))
        if cls not in classes or cls in named:
            raise SystemExit(f"--bot {name}: name at most one of your bots for each of " + ", ".join(classes))
        named[cls] = name
    return [choose(client, faction, named.get(cls), cls) for cls in classes]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leader", action="append",
                        help="exact first and last name; several with commas or by repeating the option. "
                             "Without it, or as anyone: whoever invites the companion leads it")
    parser.add_argument("--faction", choices=["exile", "dominion"], required=True)
    parser.add_argument("--party", action="append", metavar="CLASSES",
                        help="companions to bring, from warrior,medic (default: warrior)")
    parser.add_argument("--bot", action="append", help="reuse a specific bot; one for each class at most")
    parser.add_argument("--data", type=Path, default=Path(os.environ.get(
        "BEZGELOR_DATA_DIR", Path.home()/".local/share/bezgelor/data")))
    args = parser.parse_args()
    leaders, classes = split(args.leader) or ["anyone"], [c.lower() for c in split(args.party)] or ["warrior"]
    if unknown := set(classes) - set(CLASSES):
        parser.error("--party knows " + ", ".join(CLASSES) + ", not " + ", ".join(sorted(unknown)))
    classes = list(dict.fromkeys(classes))
    quests = Quests(args.data, args.faction)
    tables = Tables.load(args.data)
    token = os.environ.get("BOTLINK_TOKEN") or getpass.getpass("Local Bot Link token: ")
    client = LinkClient("ws://127.0.0.1:4510/botlink", token.strip(), "companion/0.2")
    try:
        names = crew_names(client, args.faction, classes, split(args.bot))
        bots, refused = client.attach(names)
        if len(bots) < len(names):
            raise SystemExit(str(refused))
        interrupts, pilots = Interrupts(), []
        for cls, name in zip(classes, names):
            bot = next(b for b in bots if b.character.removesuffix(" [bot]") == name.removesuffix(" [bot]"))
            client.state(bot)
            pilots.append(Pilot(bot, leaders, quests, tables, cls, interrupts, party=len(names) > 1))
        print(f"Invite {' and '.join(names)} in game. Waiting for {' or '.join(leaders)}.", flush=True)
        run(client, pilots)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if client.bots:
                client.detach(list(client.bots.values()))
        finally:
            client.close()


if __name__ == "__main__":
    main()
