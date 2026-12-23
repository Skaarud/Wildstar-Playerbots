import math
import unittest

if __package__:
    from .botlink import Bot
    from .warrior import RAMPAGE, RELENTLESS_STRIKES
    from .tactics import Tactics
else:
    from botlink import Bot
    from warrior import RAMPAGE, RELENTLESS_STRIKES
    from tactics import Tactics


class TacticsTest(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("b-1", "Companion [bot]", guid=1, world=123,
                       abilities={4: RELENTLESS_STRIKES, 2: RAMPAGE})
        self.leader = {"guid": 2, "kind": "player", "pos": [0., 0., 0.]}
        self.tactics = Tactics()

    def creature(self, guid=3, pos=None, **changes):
        unit = {"guid": guid, "kind": "creature", "pos": pos or [2.4, 0., 0.],
                "hp": 1.0, "stance": "hostile"}
        unit.update(changes)
        self.bot.units[guid] = unit
        return unit

    def tick(self, now=0., mode="assist", visible=True):
        intents = self.tactics.step(self.bot, self.leader if visible else None, mode, now)
        self.bot.events.clear()
        return intents

    def test_walking_downhill_without_jumping_between_stories(self):
        self.leader["pos"] = [20., -6.5, 0.]
        self.assertEqual(self.tick()[0][0], "move_to")
        self.tactics = Tactics()
        self.leader["pos"] = [7., -12., 0.]
        for t in (0., 1., 2., 3.):
            self.assertEqual(self.tick(t), [])
        self.assertIn("above or below", self.tactics.take_notice())
        self.assertIsNone(self.tactics.take_notice())

    def test_follow_uses_bounded_moves_and_stops_when_leader_is_lost(self):
        self.leader["pos"] = [30., 0., 0.]
        self.assertEqual(self.tick(), [("move_to", {"pos": [18., 0., 0.]})])
        self.assertEqual(self.tick(0.3), [])
        self.assertEqual(self.tick(0.6, visible=False), [("stop", {})])
        self.assertEqual(self.tick(0.9, visible=False), [])

    def test_stay_stops_motion_and_follow_ignores_engaged_creatures(self):
        self.leader["pos"] = [14., 0., 0.]
        self.assertTrue(self.tick(mode="follow"))
        self.creature(target=2)
        self.assertEqual(self.tick(0.3, mode="stay"), [("stop", {})])
        self.assertEqual(self.tick(0.6, mode="stay"), [])
        self.leader["pos"] = [0., 0., 0.]
        self.assertEqual(self.tick(0.9, mode="follow"), [])

    def test_assist_requires_engagement_and_attack_accepts_a_mark(self):
        self.creature(stance="neutral")
        self.leader["target"] = 3
        self.assertEqual(self.tick(), [])
        self.assertEqual(self.tick(0.3, mode="attack"),
                         [("face", {"target": 3}), ("cast", {"slot": 4, "target": 3})])
        self.assertEqual(self.tick(1.6), [])

    def test_damage_percepts_pick_an_engaged_target_without_player_selection(self):
        self.creature(3, [0., 0., 2.4])
        self.creature(4)
        self.bot.apply([["damage", 4, {"by": 2, "amount": 12}]])
        self.assertEqual(self.tick(), [("face", {"target": 4}), ("cast", {"slot": 4, "target": 4})])
        self.assertEqual(self.tick(8.1), [])

    def test_attack_never_targets_players_friendly_creatures_or_dead_units(self):
        self.leader["target"] = 3
        for changes in ({"stance": "friendly"}, {"hp": 0.}, {"dead": True}, {"kind": "player"}):
            self.creature(**changes)
            self.assertEqual(self.tick(mode="attack"), [])

    def test_melee_rotation_is_paced_and_obeys_known_spender_cooldown(self):
        self.creature(target=2, combat=True)
        self.assertEqual(self.tick()[-1], ("cast", {"slot": 4, "target": 3}))
        self.assertEqual(self.tick(0.3), [])
        self.assertEqual(self.tick(1.2)[-1], ("cast", {"slot": 4, "target": 3}))
        self.bot.cooldowns[58524] = 3.0
        self.assertEqual(self.tick(2.4)[-1], ("cast", {"slot": 4, "target": 3}))
        for t in (3.6, 4.8, 6.0, 7.2):
            self.assertEqual(self.tick(t)[-1], ("cast", {"slot": 2, "target": 3}))
        self.assertEqual(self.tick(8.4)[-1], ("cast", {"slot": 4, "target": 3}))

    def test_clear_default_attack_selection_when_switching_to_follow(self):
        self.creature(target=2, combat=True)
        self.bot.abilities.clear()
        self.assertEqual(self.tick()[-1], ("attack", {"target": 3}))
        self.assertEqual(self.tick(0.3, mode="follow"), [("target", {"target": None})])
        self.assertEqual(self.tick(1.5, mode="follow"), [])

    def test_holds_cast_if_cone_would_hit_another_creature(self):
        self.creature(target=2)
        self.creature(4, [4., 0., 1.])
        self.assertEqual(self.tick(), [])
        self.bot.units[4]["pos"] = [0., 0., -4.]
        self.assertEqual(self.tick(0.3)[-1], ("cast", {"slot": 4, "target": 3}))

    def test_loot_after_delayed_notification_for_defeated_target(self):
        self.creature(target=2)
        self.tick()
        self.bot.apply([["dead", 3, True]])
        self.assertEqual(self.tick(0.3), [])
        self.bot.apply([["loot", 3, [{"unit": 23, "item": 17, "count": 1}]]])
        self.bot.in_combat = True
        self.assertEqual(self.tick(0.6), [])
        self.bot.in_combat = False
        self.assertEqual(self.tick(0.9), [("loot", {})])
        self.assertEqual(self.tick(1.2), [])

    def test_combat_leash_and_world_change(self):
        self.creature(pos=[23., 0., 0.], target=2)
        self.assertEqual(self.tick(), [])
        self.bot.units[3]["pos"] = [10., 0., 0.]
        self.assertEqual(self.tick(0.3), [("move_to", {"pos": [6., 0., 0.]})])
        self.bot.apply([["world", 124, [0., 0., 0.]]])
        self.assertEqual(self.tick(0.6, visible=False), [])

    def group(self):
        self.leader["name"] = "Human Lead"
        self.bot.group = {"leader": 20, "members": [{"character": 20, "name": "Human Lead"},
                                                    {"character": 10, "name": "Companion [bot]"}]}

    def walk(self, seconds, start=0., mode="follow", visible=True, lead=()):
        """Ticks of 0.3 s with a body that walks 7 m/s. Returns where it went and every intent."""
        path, sent, lead = [list(self.bot.pos)], [], list(lead)
        for i in range(round(seconds / 0.3)):
            if lead:
                self.leader["pos"] = lead.pop(0)
                self.bot.events.append(["pos", 2, self.leader["pos"]])
            for intent, fields in self.tick(start + i * 0.3, mode, visible):
                sent.append((intent, fields))
                self.goal = fields.get("pos")
            if getattr(self, "goal", None):
                left = math.dist(self.bot.pos, self.goal)
                share = min(1., 2.1 / left) if left else 1.
                self.bot.pos = [a + (b - a) * share for a, b in zip(self.bot.pos, self.goal)]
            path.append(list(self.bot.pos))
        return path, sent

    CORNER = [[x * 2., 0., 0.] for x in range(16)] + [[30., 0., z * 2.] for z in range(1, 16)]

    def off_corner(self, pos):
        return min(abs(pos[2]) if pos[0] <= 30 else 99, abs(pos[0] - 30) if pos[2] >= 0 else 99)

    def test_follows_the_leader_round_a_corner(self):
        path, sent = self.walk(18, lead=self.CORNER)
        self.assertLess(max(map(self.off_corner, path)), 1.1)
        self.assertLessEqual(math.dist(self.bot.pos, [30., 0., 30.]), 4.)
        self.assertLess(max(math.dist(a["pos"], [30., 0., 0.]) for i, a in sent if i == "move_to"), 31)

    def test_walks_to_the_last_known_position_then_waits(self):
        self.group()
        self.walk(9.3, mode="stay", lead=self.CORNER)
        self.assertEqual(self.bot.pos, [0., 0., 0.])
        self.creature(pos=[30., 0., 20.], target=2, combat=True)
        path, sent = self.walk(18, 9.3, mode="assist", visible=False)
        self.assertLess(max(map(self.off_corner, path)), 1.1)
        self.assertLess(math.dist(self.bot.pos, [30., 0., 30.]), 0.6)
        self.assertEqual({i for i, _ in sent}, {"move_to"})
        self.assertIn("last seen", self.tactics.take_notice())
        self.assertEqual(self.walk(6, 27.3, mode="assist", visible=False)[1], [])
        self.assertIsNone(self.tactics.take_notice())

    def test_out_of_view_needs_the_group_and_obeys_stay(self):
        self.group()
        self.leader["pos"] = [30., 0., 0.]
        self.tick()
        self.assertTrue(self.tactics.may_trail(self.bot))
        self.assertEqual(self.tick(0.3, "stay", False), [("stop", {})])
        self.assertFalse(self.tactics.may_trail(self.bot))
        self.assertEqual(self.tick(0.6, "stay", False), [])
        self.assertEqual(self.tick(0.9, "follow", False)[0][0], "move_to")
        self.bot.group["leader"] = 10
        self.assertFalse(self.tactics.may_trail(self.bot))
        self.assertEqual(self.tick(1.2, "follow", False), [("stop", {})])
        self.bot.group = None
        self.assertEqual(self.tick(1.5, "follow", False), [])

    def test_a_direct_combat_move_is_not_a_trail_move(self):
        self.group()
        self.creature(pos=[10., 0., 0.], target=2)
        self.assertEqual(self.tick()[0][0], "move_to")
        self.assertFalse(self.tactics.may_trail(self.bot))

    def test_world_change_forgets_the_trail(self):
        self.group()
        self.leader["pos"] = [30., 0., 0.]
        self.tick()
        self.bot.apply([["pos", 2, [31., 0., 0.]], ["world", 124, [500., 0., 0.]]])
        self.assertEqual(self.tick(0.3, visible=False), [])
        self.assertEqual(self.tick(0.6, visible=False), [])
        self.assertEqual(self.tactics.trail.legs, [])

    def test_trail_survives_death_but_nothing_moves_while_dead(self):
        self.group()
        self.leader["pos"] = [30., 0., 0.]
        self.tick()
        self.bot.dead = True
        self.assertEqual(self.tick(0.3, visible=False), [])
        self.bot.dead = False
        self.assertEqual(self.tick(0.6, visible=False)[0][0], "move_to")

    def test_stands_still_beside_a_stationary_leader(self):
        self.walk(6, lead=[[10., 0., 0.]])
        self.assertEqual(self.walk(9, 6.)[1], [])
        self.leader["pos"] = [11., 0., 0.]
        self.assertEqual(self.walk(9, 15.)[1], [])


if __name__ == "__main__":
    unittest.main()
