import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock
from pathlib import Path
from companion import Pilot, choose
from quests import Quests
from botlink import Bot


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
