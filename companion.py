"""One persistent melee companion controlled by an exact-name party leader."""
import argparse
import getpass
import os
from pathlib import Path
import queue
import sys
import threading
import time

from botlink import Client, flat_distance
from questguide import AutoQuest
from quests import Quests
from tactics import Tactics
from telegraphs import Tables

HELP = """Commands here or by leader whisper:
  status | assist | follow | stay | nearby | mark NAME_OR_GUID | unmark
  attack (explicit pull) | find TITLE | quests | quest [ID] | turnin ID [reward]
  itemquest [ID] | talk | activate | revive | loot | come | help
  autoquest on|off|status | where (next steps) | sync (quests to compare)
  Use quit in this console to log out. Party chat commands start with buddy """


def choose(client, faction, name):
    roster = client.request("list")["bots"]
    matches = [r for r in roster if r["faction"] == faction and r["class"] == "warrior"
               and (not name or r["character"] == name.removesuffix(" [bot]"))]
    if len(matches) > 1:
        raise SystemExit("Choose --bot from " + ", ".join(r["character"] for r in matches))
    if matches:
        if matches[0]["online"]:
            raise SystemExit("Companion already online. Wait for logout before retrying.")
        return matches[0]["character"]
    if name:
        raise SystemExit("No Warrior with this name and faction on your bot account.")
    result = client.request("create", bots=[{"class": "warrior", "faction": faction}])["results"][0]
    if not result["ok"]:
        raise SystemExit(f"Creation refused: {result}")
    return result["character"]


class Pilot:
    def __init__(self, bot, name, quests, tables=None):
        self.bot, self.name, self.quests = bot, name, quests
        self.mode, self.mark = "assist", None
        self.tactics = Tactics(tables)
        self.auto = AutoQuest(quests)
        self.status = None
        self.inbox = queue.SimpleQueue()

    def leader(self):
        group = self.bot.group or {}
        if not any(m["name"] == self.name and m["character"] == group["leader"]
                   for m in group.get("members", [])):
            return None
        return next((dict(u) for u in self.bot.units.values()
                     if u["kind"] == "player" and u.get("name") == self.name), None)

    def select(self, leader):
        if self.mark not in self.bot.units:
            self.mark = None
        if self.mark is not None:
            leader["target"] = self.mark
        self.bot.leader_target = leader.get("target")

    def command(self, line, leader):
        b = self.bot
        cmd, _, arg = line.strip().partition(" ")
        cmd = cmd.lower()
        if cmd == "help":
            print(HELP)
        elif cmd == "status":
            print(self.status, self.mode, b.character, b.level, b.xp, b.hp, b.world, b.pos, b.quests)
        elif cmd == "revive" and b.dead:
            return [("resurrect", {})]
        elif cmd == "autoquest":
            self.auto.command(b, arg.strip().lower() or "status")
        elif cmd in ("where", "sync", "quests"):
            return self.quests.command(b, line.strip().lower())
        elif cmd == "come":
            if b.dead:
                print("Revive the companion first.")
            else:
                return [("regroup", {})]
        elif cmd == "stay":
            self.mode, self.mark = cmd, None
            return [("stop", {}), ("target", {"target": None})]
        elif not leader or b.dead:
            print("Waiting for your party leader in sight and a living companion.")
        elif cmd in ("assist", "follow", "attack"):
            if cmd == "attack" and not b.leader_target:
                print("Mark a creature first.")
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
                print("Marked", self.mark, found.get("name") if found else "no match")
        elif cmd == "unmark":
            self.mark = None
            if self.mode == "attack":
                self.mode = "assist"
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

    def step(self, now):
        b = self.bot
        if any(e[0] in ("world", "group") for e in b.events):
            self.mark = None
            if self.mode == "attack":
                self.mode = "assist"
        leader = self.leader()
        status = "Grouped and in sight" if leader else "Waiting for " + self.name
        if status != self.status:
            print(status, flush=True)
            self.status = status
        if not leader:
            self.mark = None
            if self.mode == "attack":
                self.mode = "assist"
        for channel, msg in b.heard:
            if leader and msg["from"] == self.name and (channel == "whisper" or
                    (channel == "party" and msg["text"].startswith(("!", "buddy ")))):
                self.inbox.put(msg["text"].removeprefix("!").removeprefix("buddy "))
        b.heard.clear()
        if b.tier == "parked":
            if self.mode == "attack":
                self.mode, self.mark = "assist", None
            return [a for a in self.tactics.step(b, None, "stay", now) if a[0] == "stop"]
        if b.invited_by:
            inviter, b.invited_by = b.invited_by, None
            return [("accept_invite", {"accept": inviter == self.name})]
        if leader:
            self.select(leader)
        if not self.inbox.empty():
            line = self.inbox.get()
            actions = self.command(line, leader)
            if actions:
                return actions
            if leader:
                self.select(leader)
        if self.mode == "attack" and leader:
            foe = b.units.get(leader.get("target"), {})
            if foe.get("dead") or not foe.get("hp"):
                self.mode, self.mark = "assist", None
        actions = self.tactics.step(b, leader, self.mode, now)
        if notice := self.tactics.take_notice():
            print(notice, flush=True)
        return self.coordinate(leader, actions, now)


def run(client, bot, pilot):
    done = threading.Event()

    def console():
        for line in sys.stdin:
            if line.strip() == "quit":
                done.set()
                return
            pilot.inbox.put(line.strip())

    threading.Thread(target=console, daemon=True).start()
    print(HELP, flush=True)
    while bot.id in client.bots and not done.is_set():
        client.pump(0.30)
        if bot.id not in client.bots:
            break
        for e in bot.events:
            if e[0] in ("quest", "objective", "xp", "level", "world", "group"):
                print(*e, flush=True)
        actions = pilot.step(time.monotonic())
        bot.events.clear()
        for intent, fields in actions:
            if bot.id not in client.bots:
                break
            if (intent not in ("stop", "target", "accept_invite", "resurrect", "regroup") and not pilot.leader()
                    and not (intent == "move_to" and pilot.tactics.may_trail(bot))):
                break
            result = client.do(bot, intent, **fields)
            if intent in ("cast", "attack"):
                pilot.tactics.warrior.result(result.ok, result.reason, result["why"], time.monotonic())
            if intent == "regroup" and not result.ok and result.reason in ("unknown_intent", "bad_intent", "bad_request"):
                print("This server cannot bring the companion to you yet (regroup patch not installed).", flush=True)
                break
            if not result.ok:
                print(intent, result.reason, flush=True)
                break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leader", required=True, help="exact first and last name")
    parser.add_argument("--faction", choices=["exile", "dominion"], required=True)
    parser.add_argument("--bot", help="reuse a specific Warrior")
    parser.add_argument("--data", type=Path, default=Path(os.environ.get(
        "BEZGELOR_DATA_DIR", Path.home()/".local/share/bezgelor/data")))
    args = parser.parse_args()
    quests = Quests(args.data, args.faction)
    tables = Tables.load(args.data)
    token = os.environ.get("BOTLINK_TOKEN") or getpass.getpass("Local Bot Link token: ")
    client = Client("ws://127.0.0.1:4510/botlink", token.strip(), "companion/0.1")
    try:
        name = choose(client, args.faction, args.bot)
        bots, refused = client.attach([name])
        if not bots:
            raise SystemExit(str(refused))
        bot = bots[0]
        client.state(bot)
        print(f"Invite {name} in game. Waiting for {args.leader}.", flush=True)
        run(client, bot, Pilot(bot, args.leader, quests, tables))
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
