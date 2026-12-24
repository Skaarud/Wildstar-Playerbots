import unittest

if __package__:
    from .botlink import Bot, Result
    from .regroup import COOLDOWN, Regroup
else:
    from botlink import Bot, Result
    from regroup import COOLDOWN, Regroup

GO = [("regroup", {})]


class RegroupTest(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("b-1", "Companion [bot]", guid=1, world=5)
        self.member = {"character": 7, "name": "First Last", "world": 5, "pos": [10., 0., 0.], "online": True}
        self.regroup = Regroup()
        self.trail = None

    def tick(self, now, mode="assist", leader=None, member=True):
        output = self.regroup.step(self.bot, leader, self.member if member else None, self.trail, mode, now)
        self.bot.events.clear()
        return output

    def refuse(self, now, reason, **details):
        self.regroup.result(Result(False, reason, details), now)
        return self.regroup.take_notice()

    def test_another_world_after_a_few_seconds(self):
        self.assertEqual(self.tick(0.), [])
        self.member["world"] = 6
        self.assertEqual(self.tick(1.), [])
        self.assertEqual(self.tick(4.), [])
        self.assertEqual(self.tick(5.1), GO)
        self.assertEqual(self.tick(5.4), [])  # until the answer
        self.regroup.result(Result(True, None, {}), 5.5)
        self.assertEqual(self.regroup.take_notice(), "Coming to you.")
        self.assertTrue(self.regroup.settling(self.bot, 6.))
        self.bot.apply([["world", 6, [0., 0., 0.]]])
        self.assertFalse(self.regroup.settling(self.bot, 6.3))
        self.assertEqual(self.tick(20.), [])

    def test_far_out_of_view_only(self):
        self.member["pos"] = [61., 0., 0.]
        self.assertEqual([self.tick(t) for t in (0., 5.)], [[], GO])
        self.setUp()
        self.member["pos"] = [61., 0., 0.]
        seen = {"guid": 2, "pos": [61., 0., 0.]}
        self.assertEqual([self.tick(t, leader=seen) for t in (0., 5., 60.)], [[], [], []])

    def test_a_trail_that_leads_nowhere(self):
        self.trail = "height"
        self.assertEqual([self.tick(t, leader={"guid": 2}) for t in (0., 5.)], [[], GO])
        self.setUp()
        self.trail = "waiting"
        self.assertEqual([self.tick(t) for t in (0., 5., 8.1)], [[], [], GO])

    def test_when_it_stays_where_it_is(self):
        self.member["world"] = 6
        for mode in ("stay", "attack"):
            self.assertEqual([self.tick(t, mode) for t in (0., 9.)], [[], []])
        for name in ("dead", "in_combat"):
            setattr(self.bot, name, True)
            self.assertEqual([self.tick(t) for t in (10., 19.)], [[], []])
            setattr(self.bot, name, False)
        self.regroup.auto = False
        self.assertEqual([self.tick(t) for t in (20., 29.)], [[], []])
        self.regroup.auto, self.member["online"] = True, False
        self.assertEqual([self.tick(t) for t in (30., 39.)], [[], []])
        self.assertEqual([self.tick(t, member=False) for t in (40., 49.)], [[], []])

    def test_cooldown_is_honoured(self):
        self.member["world"] = 6
        self.tick(0.)
        self.assertEqual(self.tick(5.), GO)
        self.assertIsNone(self.refuse(5., "cooldown", retry_ms=12000))
        self.assertEqual(self.tick(16.), [])
        self.assertEqual(self.tick(17.1), GO)
        self.regroup.result(Result(True, None, {}), 18.)
        self.regroup.settling(self.bot, 22.)
        self.assertEqual([self.tick(t) for t in (23., 40., 18. + COOLDOWN + .1)], [[], [], GO])

    def test_a_closed_place_is_said_once_and_asked_ever_less(self):
        self.member["world"] = 6
        sent, notices = [], []
        for t in range(1200):
            if self.tick(float(t)):
                sent.append(t)
                notices.append(self.refuse(float(t), "not_in_group"))
        self.assertEqual(sent, [4, 64, 184, 424, 724, 1024])
        self.assertEqual([n for n in notices if n], [notices[0]])
        self.member["world"] = 9  # the leader went elsewhere
        self.assertEqual(self.tick(1200.), GO)

    def test_come_works_in_any_mode_and_keeps_trying(self):
        self.regroup.ask(0.)
        self.assertEqual(self.tick(0., "stay"), GO)
        self.assertIn("trying again in 7 s", self.refuse(0., "cooldown", retry_ms=7000))
        self.assertEqual([self.tick(t, "stay") for t in (3., 7.1)], [[], GO])
        self.assertIn("between worlds", self.refuse(7.1, "leader_loading"))
        self.assertEqual(self.tick(12.2, "stay"), GO)
        self.assertIsNone(self.refuse(12.2, "leader_loading"))
        self.regroup.result(Result(True, None, {}), 13.)
        self.regroup.settling(self.bot, 17.)
        self.assertEqual(self.tick(60., "stay"), [])

    def test_come_waits_for_the_fight_to_end(self):
        self.bot.in_combat = True
        self.regroup.ask(0.)
        self.assertEqual(self.tick(0.), [])
        self.bot.in_combat = False
        self.assertEqual(self.tick(5.), GO)

    def test_unpatched_server_is_asked_once(self):
        self.member["world"] = 6
        self.tick(0.)
        self.assertEqual(self.tick(5.), GO)
        self.assertIsNone(self.refuse(5., "unknown_intent"))
        self.assertEqual([self.tick(t) for t in (50., 500.)], [[], []])


if __name__ == "__main__":
    unittest.main()
