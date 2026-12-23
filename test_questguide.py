import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from botlink import Bot
from questguide import AutoQuest
from quests import Quests

GIVER, SURVIVOR, YETI, FRIEND = 42, 43, 44, 45


class AutoQuestTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for file, key, rows in (
            ("creatures_part1.json", "creature2", [
                {"ID": GIVER, **{f"questIdGiven{i:02}": q for i, q in enumerate((1, 2, 3, 4, 5, 6))}, "questIdReceive00": 9},
                {"ID": SURVIVOR, "spell4IdActivate00": 1817, "activateSpellCastTime": 2000, "activateSpellMaxRange": 5.0},
                {"ID": YETI}, {"ID": FRIEND}]),
            ("quests.json", "quest2", [
                {"ID": 1}, {"ID": 2, "preq_level": 50}, {"ID": 3},
                {"ID": 4, "questIdExclusionPreq0": 5}, {"ID": 5}, {"ID": 6, "questPlayerFactionEnum": 1},
                {"ID": 9, "objective0": 90}, {"ID": 20, "objective0": 200}, {"ID": 21, "objective0": 210},
                {"ID": 22, "objective0": 220}, {"ID": 23, "objective0": 230, "objective01": 200}]),
            ("quest_objectives.json", "questobjective", [
                {"ID": 90, "type": 2, "data": YETI, "count": 1},
                {"ID": 200, "type": 12, "data": SURVIVOR, "count": 3, "flags": 2},
                {"ID": 210, "type": 18, "data": 700, "count": 1},
                {"ID": 220, "type": 8, "data": 701, "count": 5},
                {"ID": 230, "type": 5, "targetGroupIdRewardPane": 701, "count": 1}]),
            ("TargetGroup.json", "targetgroup",
             [{"ID": 700, "type": 1, "data0": FRIEND}, {"ID": 701, "type": 1, "data0": YETI}]),
            ("quest_rewards.json", "quest2reward", [{"ID": 77, "quest2Id": 9, "flags": 1}]),
        ):
            (Path(directory.name) / file).write_text(json.dumps({key: rows}), encoding="utf-8")
        self.quests = Quests(Path(directory.name), "exile")
        self.auto = AutoQuest(self.quests)
        self.auto.on = True
        self.bot = Bot(id="b-1", character="Guide [bot]", guid=1, level=4, pos=[0.0, 0.0, 0.0])
        self.leader = {"guid": 2, "kind": "player", "pos": [2.0, 0.0, 0.0], "hp": 1}
        self.now, self.said = 100.0, ""

    def unit(self, guid, creature, x, stance="friendly", **more):
        self.bot.units[guid] = {"guid": guid, "id": creature, "kind": "creature", "stance": stance, "hp": 1,
                                "pos": [float(x), 0.0, 0.0], **more}

    def hold(self, quest, state="accepted", **progress):
        self.bot.quests[quest] = {"state": state, "objectives": {k[1:]: v for k, v in progress.items()}}

    def tick(self, seconds=0.5):
        output = io.StringIO()
        with redirect_stdout(output):
            plan = self.auto.step(self.bot, self.leader, self.now)
        self.now += seconds
        self.said += output.getvalue()
        return plan

    def play(self, seconds, answer=lambda intent, fields: None):
        """Runs ticks, does what the world would (moves the bot, `answer`s an intent), returns the intents."""
        sent, until = [], self.now + seconds
        while self.now < until:
            for intent, fields in self.tick() or []:
                sent.append((intent, fields.get("quest", fields.get("target"))))
                if intent == "move_to":
                    self.bot.pos = fields["pos"]
                answer(intent, fields)
        return sent

    def accept(self, intent, fields):
        if intent == "accept_quest":
            self.hold(fields["quest"])

    def test_dwells_then_greets_and_accepts_one_per_tick(self):
        self.unit(5, GIVER, 4)
        self.assertEqual([self.tick() for _ in range(4)], [None] * 4)
        self.assertEqual(self.tick(), [("interact", {"target": 5})])
        self.assertEqual(self.tick(), [("accept_quest", {"quest": 1})])
        self.hold(1)
        self.assertEqual(self.tick(), [("accept_quest", {"quest": 3})])
        self.hold(3)
        # 2 needs a level, 6 is the other faction's, 4 and 5 shut each other out.
        self.assertEqual(self.play(30, self.accept), [])
        self.assertIn("choose with quest ID: 4, 5", self.said)
        self.assertEqual(self.said.count("shut each other out"), 1)

    def test_passing_by_accepts_nothing(self):
        self.unit(5, GIVER, 4)
        for _ in range(10):
            self.assertEqual(self.play(1.5), [])
            self.leader["pos"] = [-8.0, 0.0, 0.0]
            self.tick()
            self.leader["pos"] = [2.0, 0.0, 0.0]

    def test_refusal_cools_off_and_gives_up(self):
        self.bot.completed.update((3, 4, 5))
        self.unit(5, GIVER, 4)
        asked = []
        for _ in range(60):
            start = self.now
            asked += [(start, i) for i in self.play(10) if i[0] == "accept_quest"]
        self.assertEqual([i for _, i in asked], [("accept_quest", 1)] * 3)
        self.assertGreaterEqual(asked[1][0] - asked[0][0], 50)
        self.assertGreaterEqual(asked[2][0] - asked[1][0], 110)
        output = io.StringIO()
        with redirect_stdout(output):
            self.auto.command(self.bot, "status")
        self.assertIn("left to you: accept 1", output.getvalue())
        self.bot.level = 5  # something changed: worth asking once more
        self.assertEqual([i for i in self.play(300) if i[0] == "accept_quest"], [("accept_quest", 1)])

    def test_turns_in_only_achieved_with_receiver_near(self):
        self.bot.completed.update((1, 3, 4, 5))
        self.hold(9, _0=0)
        self.unit(5, GIVER, 5)
        self.assertEqual(self.play(10), [])
        self.hold(9, "achieved", _0=1)
        del self.bot.units[5]
        self.assertEqual(self.play(10), [])
        self.unit(5, GIVER, 30)
        self.assertEqual(self.play(10), [])
        self.unit(5, GIVER, 8)

        def finish(intent, fields):
            if intent == "turn_in":
                self.assertEqual(fields["reward"], 77)
                self.bot.apply([["quest", 9, "completed"]])

        sent = self.play(10, finish)
        self.assertEqual([s for s in sent if s[0] != "move_to"], [("interact", 5), ("turn_in", 9)])
        self.assertIn("first of 1 reward choices", self.said)

    def test_never_acts_when_off_fighting_or_alone(self):
        self.unit(5, GIVER, 4)
        self.auto.on = False
        self.assertEqual(self.play(5), [])
        self.auto.on = True
        self.bot.in_combat = True
        self.assertEqual(self.play(5), [])
        self.bot.in_combat = False
        for change in ({"combat": True}, {"dead": True}, {"pos": [40.0, 0.0, 0.0]}):
            before = dict(self.leader)
            self.leader.update(change)
            self.assertEqual(self.play(5), [])
            self.leader = before
        leader, self.leader = self.leader, None
        self.assertEqual(self.play(5), [])
        self.leader = leader
        self.assertEqual(self.play(3, self.accept)[0], ("interact", 5))

    def test_walks_up_and_uses_each_unit_once(self):
        self.hold(20, _0=0)
        for guid, x in ((6, 9), (7, 11)):
            self.unit(guid, SURVIVOR, x)
        self.unit(8, SURVIVOR, 14)  # 12 m from the leader: waits for the human

        def rescue(intent, fields):
            if intent == "activate":
                self.assertLessEqual(abs(self.bot.pos[0] - self.bot.units[fields["target"]]["pos"][0]), 4.5)
                self.hold(20, _0=self.bot.quests[20]["objectives"]["0"] + 1)

        self.assertEqual(self.play(3.5), [])
        sent = self.play(60, rescue)
        self.assertEqual([s for s in sent if s[0] == "activate"], [("activate", 6), ("activate", 7)])
        self.assertEqual(sent[sent.index(("activate", 6)) - 1], ("stop", None))
        self.assertLessEqual(len([s for s in sent if s[0] == "move_to"]), 4)

    def test_holds_still_through_the_activation(self):
        self.hold(20, _0=0)
        self.unit(6, SURVIVOR, 3)
        self.play(4)
        self.assertEqual(self.tick()[-1], ("activate", {"target": 6}))
        self.assertEqual(self.tick(2.0), [])
        self.hold(20, _0=1)
        self.assertIsNone(self.tick())

    def test_talks_by_target_group_and_the_npc_still_takes_turn_ins(self):
        self.hold(21, _0=0)
        self.unit(6, FRIEND, 3)
        self.quests.receives[FRIEND] = (21,)

        def answer(intent, fields):
            if intent == "interact" and self.bot.quests.get(21, {}).get("state") == "accepted":
                self.hold(21, "achieved", _0=1)
            elif intent == "turn_in":
                self.bot.apply([["quest", 21, "completed"]])

        self.assertEqual(self.play(12, answer), [("interact", 6), ("interact", 6), ("turn_in", 21)])

    def test_leaves_kills_and_waiting_steps_alone(self):
        self.hold(22, _0=0)  # a kill quest
        self.hold(23, _0=0, _1=0)  # "use" of a hostile creature, then a step that waits for it
        self.unit(6, YETI, 4, "hostile")
        self.unit(7, SURVIVOR, 4)
        self.assertEqual(self.play(20), [])

    def test_unreachable_unit_is_given_up(self):
        self.unit(5, GIVER, 8)
        moves = 0
        for _ in range(60):
            moves += sum(i[0] == "move_to" for i in self.tick() or [])  # the bot never gets anywhere
        self.assertLessEqual(moves, 8)

    def test_missing_tables(self):
        self.auto = AutoQuest(Quests(Path("missing")))
        self.auto.on = True
        self.hold(20, _0=0)
        self.unit(5, GIVER, 4)
        self.assertEqual(self.play(10), [])


if __name__ == "__main__":
    unittest.main()
