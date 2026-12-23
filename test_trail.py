import math
import unittest

if __package__:
    from .trail import CATCH_UP_HOP, HOP, MAX_POINTS, REPEAT, Trail
else:
    from trail import CATCH_UP_HOP, HOP, MAX_POINTS, REPEAT, Trail


class TrailTest(unittest.TestCase):
    def setUp(self):
        self.trail = Trail()
        self.now = 0.

    def lead(self, *stops, step=0.7):
        """The leader walks from stop to stop, seen every step metres."""
        for a, b in zip(stops, stops[1:]):
            count = max(1, round(math.dist(a, b) / step))
            for i in range(count + 1):
                self.now += 0.1
                self.trail.observe([x + (y - x) * i / count for x, y in zip(a, b)], self.now)

    def go(self, pos, short=0., limit=400):
        """Walks waypoint to waypoint until the trail says stop."""
        waypoints = []
        for _ in range(limit):
            self.now += 0.3
            pos = self.trail.plan(pos, self.now, short)
            if pos is None:
                return waypoints
            waypoints.append(pos)
        self.fail("never arrived")

    def test_waypoints_turn_the_corner(self):
        self.lead([0., 0., 0.], [20., 0., 0.], [20., 0., 20.])
        waypoints = self.go([0., 0., 0.])
        self.assertLess(math.dist(waypoints[-1], [20., 0., 20.]), 0.6)
        self.assertTrue(any(math.dist(w, [20., 0., 0.]) < 1.6 for w in waypoints))
        for a, b in zip([[0., 0., 0.]] + waypoints, waypoints):
            for i in range(11):
                x, _, z = [p + (q - p) * i / 10 for p, q in zip(a, b)]
                self.assertLess(min(abs(z), abs(x - 20)), 1.1)

    def test_ends_short_of_a_visible_leader(self):
        self.lead([0., 0., 0.], [10., 0., 0.])
        end = self.go([0., 0., 0.], short=2.5)[-1]
        self.assertAlmostEqual(end[0], 7.5, delta=0.6)

    def test_catch_up_takes_longer_hops(self):
        self.lead([0., 0., 0.], [12., 0., 0.])
        self.assertAlmostEqual(self.trail.plan([0., 0., 0.], 0.)[0], HOP)
        self.lead([12., 0., 0.], [100., 0., 0.])
        self.assertAlmostEqual(self.trail.plan([0., 0., 0.], 0.)[0], CATCH_UP_HOP)

    def test_skips_a_detour_only_by_a_short_level_hop(self):
        for side, height, skipped in ((3., 0., True), (8., 0., False), (3., 5., False)):
            self.setUp()
            self.lead([0., 0., 0.], [20., 0., 0.], [20., height, side], [0., height, side], [-20., height, side])
            waypoint = self.trail.plan([0., 0., 0.], self.now)
            self.assertEqual(waypoint[0] < 0, skipped)

    def test_climbs_a_known_ramp_but_not_a_lift(self):
        self.lead([0., 0., 0.], [20., 10., 0.], [0., 20., 0.])
        self.assertLess(math.dist(self.go([0., 0., 0.])[-1], [0., 20., 0.]), 0.6)
        self.setUp()
        self.lead([0., 0., 0.], [10., 0., 0.], [10., 30., 0.])
        waypoints = self.go([0., 0., 0.])
        self.assertTrue(all(w[1] < 3 for w in waypoints))
        self.assertEqual(self.trail.status, "height")

    def test_rejoins_the_trail_after_leaving_it(self):
        self.lead([0., 0., 0.], [40., 0., 0.])
        waypoints = self.go([10., 0., 8.])
        self.assertLess(math.dist(waypoints[-1], [40., 0., 0.]), 0.6)

    def test_teleport_finishes_the_old_leg_then_says_so_once(self):
        self.lead([0., 0., 0.], [20., 0., 0.])
        self.trail.observe([300., 0., 0.], self.now + 0.1)
        end = self.go([0., 0., 0.])[-1]
        self.assertLess(math.dist(end, [20., 0., 0.]), 0.6)
        notices = []
        for i in range(100):
            self.assertIsNone(self.trail.plan(end, self.now + i * 0.3))
            notices.append(self.trail.take_notice())
        self.assertEqual(self.trail.status, "jumped")
        self.assertEqual(sum(n is not None for n in notices), 1)
        self.assertGreater(self.trail.plan([280., 0., 0.], self.now + 60)[0], 280)
        self.assertEqual(len(self.trail.legs), 1)

    def test_far_without_a_trail_waits(self):
        self.trail.observe([90., 0., 0.], 0.)
        self.assertIsNone(self.trail.plan([0., 0., 0.], 0.))
        self.assertIsNone(self.trail.take_notice())
        self.trail.plan([0., 0., 0.], 3.)
        self.assertIn("too far away", self.trail.take_notice())

    def test_a_flickering_problem_is_not_spam(self):
        self.trail.observe([0., 0., 0.], 0.)
        said = 0
        for i in range(100):
            self.trail.plan([0., 0., 0.], i * 0.3)
            said += self.trail.take_notice() is not None
            self.trail.plan([5., 0., 0.], i * 0.3)
        self.assertLessEqual(said, 1 + 30 / REPEAT)

    def test_bounded_and_quiet_when_the_leader_stands(self):
        for i in range(5000):
            self.trail.observe([i * 1.6, 0., 0.], i * 0.3)
        self.assertLessEqual(len(self.trail.legs[-1]), MAX_POINTS)
        for i in range(1000):
            self.trail.observe([8000. + i % 2 * 0.2, 0., 0.], 1500 + i)
        self.assertLessEqual(len(self.trail.legs[-1]), MAX_POINTS)
        self.trail.settle()
        self.assertEqual(len(self.trail.legs[-1]), 1)

    def test_new_leader_starts_afresh(self):
        self.trail.track("One")
        self.lead([0., 0., 0.], [20., 0., 0.])
        self.trail.track("One")
        self.assertTrue(self.trail.legs)
        self.trail.track("Two")
        self.assertEqual(self.trail.legs, [])
        self.assertIsNone(self.trail.plan([0., 0., 0.], 0.))


if __name__ == "__main__":
    unittest.main()
