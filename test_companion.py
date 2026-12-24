import io
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch
from pathlib import Path
import companion
import medic
import warrior
from companion import Pilot, choose, crew_names, split
from quests import Quests
from botlink import Bot, Result
from link import LinkBot, LinkClient


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("b-1", "Test Warrior [bot]", guid=1, level=3)
        self.name = "Human Leader"
        self.p = Pilot(self.bot, self.name, Quests(Path("missing")))
        self.group = {"leader": 7, "members": [{"name": self.name, "character": 7}]}
        self.leader = {"name": self.name, "kind": "player", "pos": [14,0,0], "hp": 1}

    def tick(self, *events):
        self.bot.apply(events)
        output = self.p.step(1.0)
        self.bot.events.clear()
        return output

    def join(self):
        return self.tick(["group", self.group], ["enter", 2, self.leader])

    def test_exact_invite(self):
        for name, ok in [(self.name + "x", False), (self.name, True)]:
            self.assertEqual(self.tick(["invited", name]), [("accept_invite", {"accept": ok})])
        self.assertEqual(self.tick(["enter", 2, self.leader]), [])

    def test_invite_survives_parked_tier(self):
        self.bot.tier = "parked"
        self.assertEqual(self.tick(["invited", self.name]), [])
        self.bot.tier = "hot"
        self.assertEqual(self.tick(), [("accept_invite", {"accept": True})])
        self.assertEqual(self.p.mode, "assist")

    def test_party_buddy_and_leader_only(self):
        self.join()
        for who in ("A Stranger", self.name):
            self.tick(["chat", "party", {"from":who, "text":"buddy stay"}])
            self.assertEqual(self.p.mode, "stay" if who == self.name else "assist")

    def test_follow_stop(self):
        self.assertEqual(self.join()[0][0], "move_to")
        # Out of view the walk goes on (the trail's business); out of the group it ends.
        self.assertTrue(all(a[0] == "move_to" for a in self.tick(["leave", 2])))
        self.assertEqual(self.tick(["group", None], ["enter", 2, self.leader]), [("stop", {})])

    def test_new_leader(self):
        self.join()
        self.assertEqual(self.tick(["group", dict(self.group, leader=8)]), [("stop", {})])

    def test_command_source(self):
        self.join()
        for channel, who, text in [("party", self.name, "stay"), ("say", self.name, "!stay"),
                                   ("whisper", self.name+"x", "stay"), ("whisper", self.name, "stay")]:
            self.tick(["chat", channel, {"from":who, "text":text}])
            self.assertEqual(self.p.mode, "stay" if who == self.name and channel == "whisper" else "assist")

    def test_mark_talk_quest_then_turn_in(self):
        self.join()
        self.p.inbox.put("mark Vendor")
        self.tick(["enter", 5, {"name":"Vendor","kind":"creature","pos":[2,0,0],"stance":"friendly"}])
        self.p.inbox.put("talk")
        self.assertEqual(self.tick(), [("interact", {"target":5})])
        self.p.inbox.put("quest 42")
        self.assertEqual(self.tick(), [("accept_quest", {"quest":42})])
        self.p.inbox.put("turnin 42")
        self.assertEqual(self.tick(["quest",42,"accepted"]), [])
        self.p.inbox.put("turnin 42")
        self.assertEqual(self.tick(["quest",42,"achieved"]), [("turn_in",{"quest":42,"reward":0})])
        self.tick(["quest",42,"completed"])
        self.assertIn(42, self.bot.completed)

    def test_autoquest_commands_and_wiring(self):
        self.leader["pos"] = [1, 0, 0]
        self.join()
        self.assertFalse(self.p.auto.on)
        seen = []
        self.p.auto.step = lambda bot, leader, now: seen.append(leader) or [("interact", {"target": 5})]
        self.p.inbox.put("autoquest on")
        self.assertEqual(self.tick(), [("interact", {"target": 5})])
        self.assertTrue(self.p.auto.on)
        self.assertEqual(seen[-1]["name"], self.name)
        self.p.inbox.put("stay")
        self.tick()
        seen.clear()
        self.assertEqual(self.tick(), [])  # told to wait: no quest work either
        self.p.mode, self.p.tactics.foe = "assist", 9
        self.p.coordinate(self.leader, [], 1.0)
        self.p.tactics.foe = None
        fight = [("cast", {"slot": 0, "target": 9})]
        self.assertEqual(self.p.coordinate(self.leader, fight, 1.0), fight)
        self.assertEqual(seen, [])
        self.assertEqual(self.p.coordinate(self.leader, [("stop", {})], 1.0), [("stop", {}), ("interact", {"target": 5})])
        self.p.auto.step = lambda *a: None
        self.assertEqual(self.p.coordinate(self.leader, [("stop", {})], 1.0), [("stop", {})])
        self.p.inbox.put("autoquest off")
        self.tick()
        self.assertFalse(self.p.auto.on)

    def test_autoquest_with_the_real_tactics(self):
        self.p.quests.offers = {42: (7,)}
        self.p.quests.receives = {42: (7,)}
        self.p.inbox.put("autoquest on")
        self.bot.apply([["group", self.group], ["enter", 2, dict(self.leader, pos=[12, 0, 0])],
                        ["enter", 5, {"id":42, "kind":"creature", "stance":"friendly", "hp":1, "pos":[17,0,0]}]])
        quest_work = []
        for i in range(60):
            actions = self.p.step(100 + i * 0.35)
            self.bot.events.clear()
            for intent, fields in actions:
                if intent == "move_to":
                    self.bot.apply([["pos", 1, fields["pos"]]])
                elif intent != "stop":
                    quest_work.append((intent, fields.get("quest")))
                if intent == "accept_quest":
                    self.bot.apply([["quest", 7, "achieved"]])
                elif intent == "turn_in":
                    self.bot.apply([["quest", 7, "completed"]])
        self.assertEqual(quest_work, [("interact", None), ("accept_quest", 7), ("turn_in", 7)])
        self.assertLessEqual(abs(self.bot.pos[0] - 12), 5)  # and back beside the leader

    def test_where_sync_and_autoquest_need_no_leader(self):
        for line, said in (("where", "No active quests"), ("sync", "Holds: no quests"), ("quests", "No active quests"),
                           ("autoquest", "Autoquest is off"), ("autoquest maybe", "Usage"),
                           ("Autoquest ON", "tables are missing")):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(self.p.command(line, None), [])
            self.assertIn(said, output.getvalue())

    def test_faction_reuse(self):
        c = Mock()
        c.request.return_value = {"bots":[{"character":f, "class":"warrior", "faction":f,
                                            "online":False} for f in ("dominion","exile")]}
        self.assertEqual(choose(c, "exile", None), "exile")
        c.request.assert_called_once_with("list")

    def test_crew_from_the_roster(self):
        c = Mock()
        roster = [{"character": n, "class": k, "faction": "exile", "online": False}
                  for n, k in (("War One", "warrior"), ("War Two", "warrior"), ("Med One", "medic"))]
        c.request.return_value = {"bots": roster}
        both = ["warrior", "medic"]
        self.assertEqual(crew_names(c, "exile", both, ["War Two"]), ["War Two", "Med One"])
        self.assertEqual(crew_names(c, "exile", ["warrior"], ["War One"]), ["War One"])
        for wanted in ([], ["War One", "War Two"], ["No One"]):
            with self.assertRaises(SystemExit):
                crew_names(c, "exile", both, wanted)
        c.request.side_effect = lambda op, **k: ({"bots": roster[:1]} if op == "list" else
                                                 {"results": [{"ok": True, "character": k["bots"][0]["class"]}]})
        self.assertEqual(crew_names(c, "exile", both, []), ["War One", "medic"])
        self.assertEqual(split(["First Last, Other  One", "First Last"]), ["First Last", "Other One"])


class PatchedTests(unittest.TestCase):
    """With what the patched server tells."""

    NAMES = ("First Last", "Other One")

    def setUp(self):
        self.now = 100.0
        self.make()

    def make(self, cls="warrior", party=False):
        self.bot = LinkBot("b-1", "Test Bot [bot]", guid=1, level=3, world=5, hp=1.0)
        self.p = Pilot(self.bot, self.NAMES, Quests(Path("missing")), cls=cls, party=party)

    def tick(self, *events, wait=0.3):
        self.now += wait
        self.bot.apply(events)
        self.said = io.StringIO()
        with redirect_stdout(self.said):
            output = self.p.step(self.now)
        self.bot.events.clear()
        return output

    def answer(self, intent, fields, ok=True, reason=None, **details):
        out = io.StringIO()
        with redirect_stdout(out):
            self.p.answered(intent, fields, Result(ok, reason, details))
        return out.getvalue().strip()

    def join(self, name="First Last", character=7, guid=2, **member):
        return self.tick(["group", {"leader": character, "members": [
            {"character": character, "name": name, "online": True, **member}, {"character": 1, "name": "Test Bot [bot]"}]}],
            ["enter", guid, {"name": name, "kind": "player", "pos": [1., 0., 0.], "hp": 1.0}])

    def test_any_of_the_names_may_lead(self):
        for name, ok in (("Other One", True), ("First Last", True), ("A Stranger", False)):
            self.assertEqual(self.tick(["invited", name]), [("accept_invite", {"accept": ok})])
        self.tick()
        self.join("Other One", 8)
        self.assertEqual((self.p.name, self.p.leader()["name"]), ("Other One", "Other One"))
        for who, mode in (("First Last", "assist"), ("Other One", "stay")):
            self.tick(["chat", "whisper", {"from": who, "text": "stay"}])
            self.assertEqual(self.p.mode, mode)
        self.join("A Stranger", 9, 3)
        self.assertIsNone(self.p.leader())

    def test_anyone_may_lead_when_no_name_is_asked_for(self):
        self.p = Pilot(self.bot, ["anyone"], Quests(Path("missing")))
        self.assertEqual(self.tick(["invited", "A Stranger"]), [("accept_invite", {"accept": True})])
        self.join("A Stranger", 9, 3)
        self.assertEqual((self.p.name, self.p.leader()["name"]), ("A Stranger", "A Stranger"))
        self.tick(["chat", "whisper", {"from": "A Stranger", "text": "stay"}])
        self.assertEqual(self.p.mode, "stay")
        self.tick(["chat", "whisper", {"from": "Someone Else", "text": "follow"}])
        self.assertEqual(self.p.mode, "stay")
        self.tick(["group", {"leader": 1, "members": [{"character": 1, "name": "Test Bot [bot]"}]}])
        self.assertIsNone(self.p.leader())  # a bot never leads

    def test_leaves_the_group_of_a_leader_who_logged_out(self):
        self.join()
        self.tick(["leave", 2], ["member", 7, {"online": False}])
        self.assertNotIn(("leave_group", {}), self.tick(wait=20))
        self.tick(["member", 7, {"online": True}])
        self.tick(["member", 7, {"online": False}])
        self.assertNotIn(("leave_group", {}), self.tick(wait=20))
        self.assertEqual(self.tick(wait=11), [("leave_group", {})])
        self.p.names = self.NAMES[:1]
        self.assertNotIn(("leave_group", {}), self.tick(wait=31) + self.tick(wait=31))

    def test_come_from_another_world_by_whisper(self):
        self.join()
        self.tick(["leave", 2], ["member_pos", 7, {"world": 6, "pos": [0., 0., 0.]}],
                  ["chat", "whisper", {"from": "First Last", "text": "stay"}])
        self.assertEqual(self.p.mode, "stay")
        self.assertEqual(self.tick(["chat", "whisper", {"from": "First Last", "text": "come"}]), [("regroup", {})])
        self.assertEqual(self.answer("regroup", {}), "Coming to you.")
        self.p.regroup.moving_until = self.now + 3
        self.assertEqual(self.tick(), [])
        self.assertEqual(self.tick(["world", 6, [0., 0., 0.]]), [])
        self.assertIsNone(self.p.regroup.moving_until)
        self.assertEqual(self.p.mode, "stay")

    def test_comes_by_itself_unless_told_not_to(self):
        self.join()
        self.p.inbox.put("autocome off")
        self.tick(["leave", 2], ["member_pos", 7, {"world": 6, "pos": [0., 0., 0.]}])
        self.assertIn("off", self.said.getvalue())
        self.assertNotIn(("regroup", {}), self.tick(wait=5) + self.tick(wait=5))
        self.p.inbox.put("autocome on")
        self.tick()
        self.assertEqual(self.tick(wait=5)[-1], ("regroup", {}))
        self.assertTrue(self.p.allowed("regroup"))
        self.assertFalse(self.p.allowed("cast"))

    def test_come_without_the_patch_or_a_group(self):
        self.p.inbox.put("come")
        self.assertEqual(self.tick(), [])
        self.assertIn("Invite", self.said.getvalue())
        self.join()
        self.p.inbox.put("come")
        self.assertEqual(self.tick(), [("regroup", {})])
        self.assertIn("not installed", self.answer("regroup", {}, False, "unknown_intent"))
        self.p.inbox.put("come")
        self.assertEqual(self.tick(), [])
        self.assertIn("not installed", self.said.getvalue())

    def test_shared_quests(self):
        self.join()
        yes, no = ({"quest": 42, "accept": a} for a in (True, False))
        self.assertEqual(self.tick(["quest_shared", 42, 2]), [("accept_share", yes)])
        self.assertEqual(self.said.getvalue(), "")
        self.assertEqual(self.answer("accept_share", yes), "Took the shared quest 42.")
        self.assertIn("not_shared", self.answer("accept_share", yes, False, "not_shared"))
        self.assertEqual(self.tick(["quest_shared", 42, 55]), [("accept_share", no)])
        self.assertIn("only its leader", self.said.getvalue())
        self.assertEqual(self.answer("accept_share", no), "")
        self.p.auto.on = True
        self.assertEqual(self.tick(["quest_shared", 42, 2]), [("accept_share", yes)])
        self.p.quests.definitions[42] = {"preq_level": 9}
        self.assertEqual(self.tick(["quest_shared", 42, 2]), [("accept_share", no)])
        self.assertIn("needs level 9", self.said.getvalue())
        self.assertEqual(self.tick(["quest", 42, "accepted"], ["quest_shared", 42, 2]), [("accept_share", no)])

    def test_ready_check_and_portal(self):
        self.join()
        self.assertEqual(self.tick(["ready_check", 7]), [("ready", {"ready": True})])
        self.assertNotIn("ready", [a[0] for a in self.tick()])
        asked = {"difficulties": ["normal", "veteran"], "existing": None}
        self.assertEqual(self.tick(["instance", 5, asked]), [])  # nobody sent it there
        self.p.inbox.put("mark Gate")
        self.tick(["enter", 5, {"name": "Gate", "kind": "object", "pos": [2., 0., 0.]}])
        self.p.inbox.put("portal")
        self.assertEqual(self.tick()[-1], ("interact", {"target": 5, "as": "portal"}))
        self.assertEqual(self.tick(["instance", 5, asked]), [("enter_instance", {"difficulty": "normal"})])

    def test_bar_for_the_class_but_not_while_staying(self):
        for cls, desired in (("warrior", warrior.desired_bar(3)), ("medic", medic.desired_bar(3))):
            self.make(cls)
            self.bot.book = set(desired)
            self.p.mode = "stay"
            self.assertEqual(self.tick(), [])
            self.p.mode = "assist"
            self.assertEqual(self.tick(), [("set_abilities", {"slots": {str(i): a for i, a in enumerate(desired)}})])
            self.assertTrue(self.p.allowed("set_abilities"))
            self.assertEqual(self.answer("set_abilities", {}), "Ability bar set.")

    def test_a_medic_heals_and_answers_to_its_class(self):
        self.make("medic", party=True)
        self.bot.abilities = {0: medic.EMISSION.base}
        self.join()
        self.assertIn("[medic] Grouped", self.said.getvalue())
        self.assertEqual(self.tick(["hp", 2, 0.5]), [("face", {"target": 2}), ("cast", {"slot": 0})])
        self.answer("cast", {}, False, "cast_refused", why="no_charges")
        self.assertIn(medic.EMISSION.base, self.p.tactics.blocked)
        for text, mode in (("buddy warrior stay", "assist"), ("buddy medic follow", "follow"), ("buddy stay", "stay")):
            self.tick(["chat", "party", {"from": "First Last", "text": text}])
            self.assertEqual(self.p.mode, mode)

    def test_two_bots_on_one_connection(self):
        """The real loop: the healer's cast is never answered, and the Warrior still follows."""
        test = self

        class Fake(LinkClient):
            def __init__(self):
                self.asked, self.bots, self.answers, self.sent, self.due = {}, {}, {}, [], []
                self.on_message, self.log = None, lambda text: None

            def do_nowait(self, bot, intent, **fields):
                self.sent.append((bot.id, intent))
                if intent != "cast":
                    self.due.append({"op": "result", "bot": bot.id, "id": len(self.sent), "ok": True})
                return len(self.sent)

            def pump(self, seconds):
                test.clock += seconds
                due, self.due = self.due, []
                for message in due:
                    self._dispatch(message)
                if test.clock > 6:
                    self.bots.clear()

        self.clock, client, pilots = 0.0, Fake(), []
        group = {"leader": 7, "members": [{"character": 7, "name": "First Last"}]}
        for id, cls, slot in (("b-1", "warrior", {}), ("b-2", "medic", {0: medic.EMISSION.base})):
            bot = client.bots[id] = LinkBot(id, cls, guid=int(id[2:]), abilities=slot)
            bot.apply([["group", group], ["enter", 9, {"name": "First Last", "kind": "player", "hp": 0.5,
                                                      "pos": [12., 0., 0.]}]])
            pilots.append(Pilot(bot, "First Last", self.p.quests, cls=cls, party=True))
        with patch.object(time, "monotonic", lambda: self.clock), redirect_stdout(io.StringIO()), \
                patch.object(companion.sys, "stdin", io.StringIO("")):
            companion.run(client, pilots)
        self.assertEqual([s for s in client.sent if s[0] == "b-2"], [("b-2", "face"), ("b-2", "cast")])
        self.assertGreaterEqual(client.sent.count(("b-1", "move_to")), 4)
