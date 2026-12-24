import time
import unittest

if __package__:
    from .botlink import Bot, Result
    from .link import AbilityBar, Hands, Interrupts, LinkBot, LinkClient, resource
    from .medic import DISCHARGE, EMISSION, GAMMA_RAYS, PARALYTIC_SURGE, desired_bar
else:
    from botlink import Bot, Result
    from link import AbilityBar, Hands, Interrupts, LinkBot, LinkClient, resource
    from medic import DISCHARGE, EMISSION, GAMMA_RAYS, PARALYTIC_SURGE, desired_bar

SELF = {"guid": 1, "level": 3, "pos": [0., 0., 0.], "hp": 1.0, "world": 5, "class": "medic",
        "resources": {"class": [4.0, 4.0], "focus": [1000.0, 1000.0]}}
STARTERS = [DISCHARGE.base, PARALYTIC_SURGE.base, GAMMA_RAYS.base]


def refusal(reason, **details):
    return Result(False, reason, details)


class LinkBotTest(unittest.TestCase):
    def setUp(self):
        self.bot = LinkBot("b-1", "Companion [bot]")
        self.bot.attached({"self": SELF})

    def test_state_and_resources(self):
        self.assertIsNone(self.bot.book)
        self.assertEqual((self.bot.cls, self.bot.resources["class"]), ("medic", (4.0, 4.0)))
        self.bot.state({"self": SELF, "quests": [], "book": STARTERS})
        self.bot.apply([["resource", "class", 2.33, 4.0], ["item", {"item": EMISSION.base, "at": [4, 9], "count": 1}],
                        ["item", {"item": 7, "at": [1, 0], "count": 1}]])
        self.assertEqual(resource(self.bot, "class"), 2.33)
        self.assertEqual(self.bot.book, {*STARTERS, EMISSION.base})
        self.assertEqual([i["item"] for i in self.bot.items], [7])

    def test_an_unpatched_server_leaves_everything_empty(self):
        self.bot = LinkBot("b-1", "Companion [bot]")
        self.bot.attached({"self": {"guid": 1, "level": 3, "pos": None}})
        self.bot.state({"self": {"guid": 1, "level": 3, "pos": None}, "quests": []})
        self.assertIsNone(self.bot.book)
        self.assertIsNone(resource(self.bot, "class"))
        self.assertIsNone(resource(Bot("b-2", "Plain [bot]"), "class"))
        self.assertEqual(AbilityBar(desired_bar).step(self.bot, 0.), [])

    def test_group_members_keep_what_is_known(self):
        member = {"character": 7, "name": "First Last", "leader": True, "world": None, "pos": None, "hp": None}
        self.bot.apply([["group", {"leader": 7, "members": [member]}],
                        ["member", 7, {"level": 4, "hp": 0.5, "online": True}],
                        ["member_pos", 7, {"world": 9, "zone": 2, "pos": [1., 2., 3.]}],
                        ["member", 99, {"hp": 0.1}],
                        ["group", {"leader": 7, "members": [member, {"character": 8, "name": "Other One"}]}]])
        known = self.bot.member(7)
        self.assertEqual((known["hp"], known["world"], known["pos"], known["online"]), (0.5, 9, [1., 2., 3.], True))
        self.assertIsNone(self.bot.member(99))
        self.bot.apply([["group", None], ["member", 7, {"hp": 1.0}]])
        self.assertIsNone(self.bot.member(7))

    def test_interrupt_armor_shares_ready_check_and_instance(self):
        self.bot.apply([["enter", 3, {"kind": "creature", "pos": [0., 0., 0.], "interrupt_armor": 2}],
                        ["interrupt_armor", 3, 1], ["interrupt_armor", 44, 1], ["quest_shared", 42, 2],
                        ["ready_check", 7], ["instance", 5, {"difficulties": ["normal"], "existing": None}],
                        ["something_new", 1, 2]])
        self.assertEqual(self.bot.units[3]["interrupt_armor"], 1)
        self.assertEqual(self.bot.shares[42][0], 2)
        self.assertEqual((self.bot.ready_check, self.bot.instance[0]), (7, 5))
        self.bot.in_combat = True
        self.bot.apply([["world", 6, [0., 0., 0.]]])
        self.assertEqual((self.bot.shares, self.bot.instance, self.bot.in_combat), ({}, None, False))


class FakeClient(LinkClient):
    """The real dispatching without a socket."""

    def __init__(self):
        self.asked, self.bots, self.answers, self.sent = {}, {}, {}, []
        self.on_message, self.log, self.ids = None, lambda text: None, 0

    def do_nowait(self, bot, intent, **fields):
        self.ids += 1
        self.sent.append((bot.id, intent, fields))
        return self.ids

    def reply(self, bot, id, ok=True, **more):
        self._dispatch({"op": "result", "bot": bot.id, "id": id, "ok": ok, **more})


class HandsTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        for id in ("b-1", "b-2"):
            self.client._dispatch({"op": "attached", "bot": id, "character": id, "self": SELF})
        self.heard = []
        self.may = lambda intent: True
        self.one, self.two = (Hands(self.client, bot, lambda i: self.may(i), lambda *a: self.heard.append(a))
                              for bot in self.client.bots.values())

    def test_one_bot_waiting_does_not_hold_up_the_other(self):
        self.assertIsInstance(self.one.bot, LinkBot)
        self.one.give([("face", {"target": 3}), ("cast", {"slot": 0})], 0.)
        self.two.give([("stop", {})], 0.)
        self.assertEqual([s[:2] for s in self.client.sent], [("b-1", "face"), ("b-2", "stop")])
        self.client.reply(self.two.bot, 2)
        self.assertEqual((self.one.idle, self.two.idle), (False, True))
        self.client.reply(self.one.bot, 1)
        self.assertEqual(self.client.sent[-1], ("b-1", "cast", {"slot": 0}))
        self.client.reply(self.one.bot, 3)
        self.assertTrue(self.one.idle)
        self.assertEqual(self.client.answers, {})

    def test_a_refusal_or_a_lost_leader_ends_the_batch(self):
        self.one.give([("face", {}), ("cast", {})], 0.)
        self.client.reply(self.one.bot, 1, ok=False, reason="not_in_view")
        self.assertTrue(self.one.idle)
        self.assertEqual(self.heard[-1][2].reason, "not_in_view")
        self.one.give([("face", {}), ("cast", {})], 0.)
        self.may = lambda intent: False
        self.client.reply(self.one.bot, 2)
        self.assertTrue(self.one.idle)
        self.assertEqual(len(self.client.sent), 2)

    def test_throttled_waits_and_silence_ends(self):
        self.one.give([("stop", {})], 0.)
        self.client.reply(self.one.bot, 1, ok=False, reason="throttled", retry_ms=500)
        self.one.poll(time.monotonic())
        self.assertEqual((len(self.client.sent), self.heard), (1, []))
        later = time.monotonic() + 1
        self.one.poll(later)
        self.assertEqual(len(self.client.sent), 2)
        self.one.poll(later + 11)
        self.assertEqual((self.heard[-1][2].reason, self.one.idle, self.client.asked), ("no_answer", True, {}))


class InterruptsTest(unittest.TestCase):
    def test_armor_and_the_other_bot(self):
        plan, one, two = Interrupts(), Bot("b-1", "One [bot]"), Bot("b-2", "Two [bot]")
        foe = {"guid": 3}
        for armor, worth in ((None, True), (0, True), (1, True), (2, False), (-1, False)):
            self.assertEqual(plan.worth(one, dict(foe, interrupt_armor=armor), 0.), worth)
        plan.claim(one, foe, 0.)
        self.assertFalse(plan.worth(two, foe, 1.))
        self.assertTrue(plan.worth(one, foe, 1.))
        self.assertTrue(plan.worth(two, foe, 2.))
        foe["interrupt_armor"] = 1
        plan.claim(one, foe, 5.)
        self.assertTrue(plan.worth(two, foe, 5.1))  # one strips, one interrupts
        foe["interrupt_armor"] = 0
        self.assertTrue(plan.worth(two, foe, 5.2))


class AbilityBarTest(unittest.TestCase):
    def setUp(self):
        self.bot = LinkBot("b-1", "Healer [bot]", level=6, book=set(STARTERS) | {EMISSION.base},
                           abilities={0: DISCHARGE.base, 1: GAMMA_RAYS.base, 9: 555})
        self.bar = AbilityBar(desired_bar)

    def test_sets_the_whole_bar_once_and_only_known_abilities(self):
        slots = self.bar.step(self.bot, 0.)[0][1]["slots"]
        self.assertEqual(slots, {"0": DISCHARGE.base, "1": EMISSION.base, "2": PARALYTIC_SURGE.base,
                                 "3": GAMMA_RAYS.base})  # the last kept its place on the bar
        self.assertEqual(self.bar.step(self.bot, 1.), [])
        self.bot.apply([["abilities", slots]])
        self.assertEqual(self.bar.step(self.bot, 20.), [])

    def test_waits_for_combat_death_and_parking(self):
        for name, value, calm in (("in_combat", True, False), ("dead", True, False), ("tier", "parked", "hot")):
            setattr(self.bot, name, value)
            self.assertEqual(self.bar.step(self.bot, 0.), [])
            setattr(self.bot, name, calm)
        self.assertTrue(self.bar.step(self.bot, 0.))

    def test_refusals(self):
        self.bar.step(self.bot, 0.)
        for n in range(1, 6):  # a fight is no reason to give up
            self.assertIsNone(self.bar.result(refusal("set_refused", why="in_combat"), 0.))
            self.assertTrue(self.bar.step(self.bot, n * 11.))
        self.assertIsNone(self.bar.result(refusal("set_refused", why="slot_locked"), 60.))
        self.bot.book.add(26120)
        self.bot.book.discard(26120)
        self.assertEqual(self.bar.locked, 1)
        self.assertIn("unknown_ability", self.bar.result(refusal("set_refused", why="unknown_ability"), 61.))
        self.assertEqual(self.bar.step(self.bot, 999.), [])
        self.bot.level = 7
        self.assertTrue(self.bar.step(self.bot, 1000.))
        self.assertIsNone(self.bar.result(refusal("unknown_intent"), 1000.))
        self.bot.level = 8
        self.assertEqual(self.bar.step(self.bot, 2000.), [])


if __name__ == "__main__":
    unittest.main()
