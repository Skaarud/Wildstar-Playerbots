import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from botlink import Bot
from quests import Quests


class QuestCommandsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.bot = Bot(id="b-1", character="Guide [bot]", level=4)
        self.bot.leader_target = 17
        self.bot.units[17] = {"id": 42, "name": "Scout", "kind": "creature"}

    def write_guide_tables(self):
        self.write_table("creatures_part1.json", "creature2", [
            {"ID": 42, "localizedTextIdName": 1, "questIdGiven00": 10, "questIdGiven01": 11, "questIdReceive00": 12},
            {"ID": 43, "localizedTextIdName": 2, "spell4IdActivate00": 1817, "activateSpellCastTime": 2000,
             "activateSpellMaxRange": 5.0},
            {"ID": 44, "localizedTextIdName": 3},
        ])
        self.write_table("quests.json", "quest2", [
            {"ID": 10, "localizedTextIdTitle": 10}, {"ID": 11, "preq_level": 9},
            {"ID": 12, "WorldLocation2IdReceiver": 71},
            {"ID": 13, "objective0": 130, "objective02": 131},
            {"ID": 14, "objective0": 140}, {"ID": 15, "objective0": 150},
        ])
        self.write_table("quest_objectives.json", "questobjective", [
            {"ID": 130, "type": 12, "data": 43, "count": 2, "localizedTextIdFull": 20, "worldLocationsIdIndicator00": 70},
            {"ID": 131, "type": 3, "data": 42, "count": 1, "flags": 2},
            {"ID": 140, "type": 8, "data": 900, "count": 8, "localizedTextIdFull": 21, "questDirectionId": 5},
            {"ID": 150, "type": 3, "data": 42, "count": 1, "localizedTextIdFull": 22},
        ])
        self.write_table("TargetGroup.json", "targetgroup",
                         [{"ID": 900, "type": 11, "data0": 901, "data1": 900}, {"ID": 901, "type": 1, "data3": 44}])
        self.write_table("QuestDirection.json", "questdirection", [{"ID": 5, "questDirectionEntryId00": 6}])
        self.write_table("QuestDirectionEntry.json", "questdirectionentry", [{"ID": 6, "worldLocation2Id": 71}])
        self.write_table("world_locations.json", "worldlocation2", [
            {"ID": 70, "worldId": 426, "worldZoneId": 35, "position0": 30, "position1": 1, "position2": 40},
            {"ID": 71, "worldId": 51, "position0": 5, "position1": 6, "position2": 7}])
        self.write_table("zones.json", "zones", [{"id": 35, "name_text_id": 4}])
        self.write_table("quest_rewards.json", "quest2reward", [
            {"ID": 9, "quest2Id": 12, "flags": 1}, {"ID": 7, "quest2Id": 12, "flags": 1},
            {"ID": 3, "quest2Id": 12, "flags": 0}])
        self.write_table("texts.json", "texts", {
            1: "Scout", 2: "Trapped Survivor{p:Trapped Survivors}", 3: "Yeti", 4: "Northern Wilds", 10: "Wild Hunt",
            20: 'Rescue $m(creature=43) near <text Link="Location:1">camp</text>', 21: "Kill yeti",
            22: "Speak with $(creature=42)"})
        self.bot.world = 426

    def write_table(self, file, key, rows):
        (self.data / file).write_text(json.dumps({key: rows}), encoding="utf-8")

    def command(self, text):
        output = io.StringIO()
        with redirect_stdout(output):
            intents = Quests(self.data).command(self.bot, text)
        return intents, output.getvalue()

    def test_dynamic_progress_and_checklist(self):
        self.write_table("quests.json", "quest2", [{"ID":3480, "objective0":4565, "objective01":42}])
        self.write_table("quest_objectives.json", "questobjective",
                         [{"ID":4565,"type":8,"count":8,"flags":4},{"ID":42,"type":10,"count":3}])
        self.bot.quests[3480] = {"state":"accepted","objectives":{"0":463,"1":5}}
        output = self.command("quests")[1]
        self.assertIn("46.3%", output)
        self.assertIn("2/3", output)

    def test_explicit_intents_work_without_tables(self):
        self.assertEqual(self.command("quest 34")[0], [("accept_quest", {"quest": 34})])
        self.assertEqual(self.command("talk")[0], [("interact", {"target": 17})])
        self.assertEqual(self.command("activate")[0], [("activate", {"target": 17})])
        self.assertIn("data is unavailable", self.command("quest")[1])
        self.bot.units.clear()
        for verb in ("talk", "activate", "quest"):
            intents, status = self.command(verb)
            self.assertEqual(intents, [])
            self.assertIn("can see", status)

    def test_lists_choices_and_filters_known_requirements(self):
        self.write_table("creatures_part1.json", "creature2", [
            {"ID": 42, **{f"questIdGiven{i:02}": i + 1 for i in range(6)}},
        ])
        self.write_table("quests.json", "quest2", [
            {"ID": 1, "localizedTextIdTitle": 101},
            {"ID": 2, "localizedTextIdTitle": 102},
            {"ID": 3, "preq_level": 5},
            {"ID": 4, "preq_quest0": 100},
            {"ID": 5, "questIdExclusionPreq0": 99},
            {"ID": 6, "preq_quest0": 100, "preq_quest01": 99, "preq_flags": 1},
        ])
        self.write_table("texts.json", "texts", {101: "Wild Hunt", 102: "Survey"})
        self.bot.completed.add(99)
        self.bot.quests[6] = {"state": "accepted", "objectives": {}}
        intents, status = self.command("quest")
        self.assertEqual(intents, [])
        self.assertIn("1 (Wild Hunt), 2 (Survey).", status)
        self.bot.completed.add(2)
        self.assertEqual(self.command("quest")[0], [("accept_quest", {"quest": 1})])

    def test_status_and_turn_in_use_live_percepts(self):
        self.write_table("quests.json", "quest2", [{"ID": 5, "localizedTextIdTitle": 123}])
        self.write_table("texts.json", "texts", {123: "Missing Cargo"})
        self.bot.apply([["quest", 5, "accepted"], ["objective", 5, 0, 3]])
        self.assertIn("5 (Missing Cargo): accepted (objective 0 = 3)", self.command("quests")[1])
        self.assertEqual(self.command("turnin 5")[0], [])
        self.bot.apply([["quest", 5, "achieved"]])
        self.assertEqual(self.command("turnin 5")[0], [("turn_in", {"quest": 5, "reward": 0})])
        self.assertEqual(self.command("turnin 5 2")[0], [("turn_in", {"quest": 5, "reward": 2})])

    def test_itemquest_uses_bag_slots_and_lists_ambiguous_starters(self):
        self.bot.items = [
            {"item": 51, "at": [0, 3], "starts_quest": 5},
            {"item": 51, "at": [1, 21], "starts_quest": 5},
            {"item": 52, "at": [1, 22]},
            {"item": 53, "at": [1, 23], "starts_quest": 7},
        ]
        self.assertEqual(self.command("itemquest")[0], [])
        self.assertIn("5, 7", self.command("itemquest")[1])
        intent = [("accept_quest", {"quest": 5, "at": [1, 21]})]
        self.assertEqual(self.command("itemquest 5")[0], intent)
        self.bot.completed.add(7)
        self.assertEqual(self.command("itemquest")[0], intent)

    def test_where_names_target_and_location(self):
        self.write_guide_tables()
        self.bot.quests = {13: {"state": "accepted", "objectives": {"0": 1}},
                           14: {"state": "accepted", "objectives": {"0": 500}},
                           15: {"state": "accepted", "objectives": {}}, 12: {"state": "achieved", "objectives": {}}}
        self.bot.units[17].update(guid=17, pos=[3, 0, 4])
        intents, text = self.command("where")
        self.assertEqual(intents, [])
        self.assertIn("13: next 1/2 Rescue Trapped Survivors near camp (use Trapped Survivor). "
                      "At world 426 (Northern Wilds) x=30 y=1 z=40, 50 m away.", text)
        self.assertIn("14: next 50.0% Kill yeti (kill Yeti). At world 51 x=5 y=6 z=7, another world.", text)
        self.assertIn("15: next 0/1 Speak with Scout (talk to Scout, in view 5 m away). No map location", text)
        self.assertIn("12: ready to turn in to Scout, in view 5 m away. At world 51", text)
        # Column objective02 is the second step: the server counts the filled ones. It waits for the first.
        self.bot.quests = {13: {"state": "accepted", "objectives": {"0": 2}}}
        self.assertIn("13: next 0/1 Objective (talk to Scout", self.command("where")[1])

    def test_sync_compares_offers_in_view(self):
        self.write_guide_tables()
        self.bot.quests[13] = {"state": "accepted", "objectives": {}}
        text = self.command("sync")[1]
        self.assertIn("Holds: 13 accepted.", text)
        self.assertIn("Scout offers 10 (Wild Hunt): could take it", text)
        self.assertIn("Scout offers 11: needs level 9", text)
        self.bot.completed.add(10)
        self.assertIn("No quest it could still take", self.command("sync")[1])

    def test_missing_tables_degrade(self):
        self.bot.quests[13] = {"state": "accepted", "objectives": {"0": 1}}
        self.assertIn("no objective data", self.command("where")[1])
        self.assertIn("giver data is unavailable", self.command("sync")[1])
        (self.data / "quests.json").write_text("{broken", encoding="utf-8")
        self.assertIn("13: accepted (objective 0 = 1)", self.command("quests")[1])
        self.write_guide_tables()
        for file in ("texts.json", "world_locations.json", "TargetGroup.json"):
            (self.data / file).unlink()
        self.assertIn("13: next 1/2 Objective (use creature #43). No map location", self.command("where")[1])

    def test_turn_in_takes_the_first_choice_unless_told(self):
        self.write_guide_tables()
        self.bot.quests[12] = {"state": "achieved", "objectives": {}}
        intents, text = self.command("turnin 12")
        self.assertEqual(intents, [("turn_in", {"quest": 12, "reward": 7})])
        self.assertIn("first of 2 reward choices", text)
        self.assertEqual(self.command("turnin 12 9")[0], [("turn_in", {"quest": 12, "reward": 9})])
        self.assertEqual(self.command("turnin 12 0")[0], [("turn_in", {"quest": 12, "reward": 0})])

    def test_faction_and_contracts(self):
        self.write_table("quests.json", "quest2", [
            {"ID": 1, "questPlayerFactionEnum": 0}, {"ID": 2, "questPlayerFactionEnum": 1},
            {"ID": 3, "questPlayerFactionEnum": 2}, {"ID": 4, "flags": 0x80000}])
        quests = Quests(self.data, "exile")
        self.assertEqual([quests._available(self.bot, q) for q in (1, 2, 3, 4)], [True, False, True, False])

    def test_invalid_input_never_emits_an_intent(self):
        for command in ("quest 0", "quest 32768", "turnin", "turnin 1 -1", "talk 5", "itemquest what", "where now"):
            with self.subTest(command=command):
                intents, status = self.command(command)
                self.assertEqual(intents, [])
                self.assertIn("Usage", status)


if __name__ == "__main__":
    unittest.main()
