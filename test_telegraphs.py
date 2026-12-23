import contextlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .botlink import Bot
    from .telegraphs import (CIRCLE, CONE, CROSS, ELLIPSE, LONG_CONE, PIE, RECTANGLE, RING, SQUARE,
                             Placed, Shape, Tables, Telegraphs, Timing, inside, safe_point)
else:
    from botlink import Bot
    from telegraphs import (CIRCLE, CONE, CROSS, ELLIPSE, LONG_CONE, PIE, RECTANGLE, RING, SQUARE,
                            Placed, Shape, Tables, Telegraphs, Timing, inside, safe_point)

ORIGIN = [0., 0., 0.]


def ahead(distance, degrees=0.):
    """A point in front of a caster at the origin with yaw 0, turned to its left."""
    a = math.radians(degrees)
    return [-distance * math.sin(a), 0., -distance * math.cos(a)]


class GeometryTest(unittest.TestCase):
    def check(self, shape, hits, misses, yaw=0., **sizes):
        sizes = {"hit_radius": 0., **sizes}
        for point in hits:
            self.assertTrue(inside(shape, ORIGIN, yaw, point, **sizes), point)
        for point in misses:
            self.assertFalse(inside(shape, ORIGIN, yaw, point, **sizes), point)

    def test_circle_counts_half_the_hit_radius(self):
        circle = Shape(1, CIRCLE, 5.)
        self.check(circle, [[5., 0., 0.], [3., 9., 4.]], [[5.1, 0., 0.]])
        self.check(circle, [[5.4, 0., 0.]], [[6., 0., 0.]], hit_radius=1.)

    def test_ring(self):
        self.check(Shape(1, RING, 3., 6.), [ahead(3), ahead(6, 90)], [ORIGIN, ahead(2.9), ahead(6.1)])
        self.check(Shape(1, RING, 3., 6.), [ahead(2.6)], [ahead(2.4)], hit_radius=1.)

    def test_square_reaches_behind_and_rectangle_does_not(self):
        # Two wide to either side, five high, ten long.
        self.check(Shape(1, SQUARE, 2., 5., 10.), [ahead(9.9), ahead(9.9, 180), [1.9, 4., 0.]],
                   [ahead(10.1), [2.1, 0., 0.], [0., 5., -1.]])
        self.check(Shape(1, RECTANGLE, 2., 5., 10.), [ahead(5), [1.9, 0., -9.9]], [ahead(5, 180), [2.1, 0., -5.]])
        self.check(Shape(1, RECTANGLE, 2., 5., 10.), [[2.4, 0., -5.], [0., 0., .4]], [[2.6, 0., -5.]], hit_radius=1.)

    def test_cross_has_two_centred_arms(self):
        # Ten wide and thirty-four long: full sizes.
        self.check(Shape(1, CROSS, 10., 0., 34.), [[16.9, 0., 4.9], [4.9, 0., -16.9]],
                   [[6., 0., 6.], [17.1, 0., 0.]])

    def test_cone_angle_and_radii(self):
        # Row 168: one to seven metres, 100 degrees plus half of param00.
        for kind in (CONE, LONG_CONE):
            self.check(Shape(168, kind, 1., 7., 100.), [ahead(4), ahead(6.9, 50), ahead(6.9, -50)],
                       [ahead(.9), ahead(7.1), ahead(4, 51), ahead(4, -51), ahead(4, 180)])
        self.check(Shape(168, CONE, 1., 7., 100.), [ahead(.6), ahead(7.4)], [ahead(7.6)], caster_radius=1.)

    def test_pie_spares_the_wedge_in_front(self):
        self.check(Shape(1, PIE, 0., 8., 90.), [ahead(5, 90), ahead(5, 180), ahead(5, 46)],
                   [ahead(5), ahead(5, 44), ahead(8.1, 180)])

    def test_only_the_known_ellipsoid_hits(self):
        self.check(Shape(7403, ELLIPSE, 2., 14., 4.), [ahead(3.9), [1.9, 13., 0.]],
                   [ahead(4.1), [2.1, 0., 0.], [0., 14., 0.]])
        self.check(Shape(1, ELLIPSE, 2., 14., 4.), [], [ORIGIN])
        self.check(Shape(1, 99, 5.), [], [ORIGIN])

    def test_yaw_turns_every_directed_shape_like_the_face_intent(self):
        # Facing +x is atan2(-1, 0) for the server.
        east = -math.pi / 2
        self.check(Shape(1, CONE, 0., 7., 60.), [[5., 0., 0.]], [[-5., 0., 0.], [0., 0., -5.]], yaw=east)
        self.check(Shape(1, RECTANGLE, 1., 5., 7.), [[5., 0., .9]], [[-5., 0., 0.], [0., 0., -5.]], yaw=east)
        self.check(Shape(1, CROSS, 1., 0., 20.), [ahead(9, 45), ahead(9, 135)], [ahead(9)], yaw=math.pi / 4)


class SafePointTest(unittest.TestCase):
    def leave(self, shape, start, yaw=0., **options):
        area = Placed(shape, ORIGIN, yaw, 0., 9.)
        point = safe_point(start, [area], **options)
        self.assertFalse(inside(shape, ORIGIN, yaw, point, 1., 2.))
        return point, math.dist(start, point)

    def test_leaves_circle_cone_and_rectangle_by_the_short_way(self):
        self.assertLessEqual(self.leave(Shape(1, CIRCLE, 6.), [4., 0., 0.])[1], 4.)
        self.assertLessEqual(self.leave(Shape(1, CONE, 0., 15., 60.), ahead(8, 25))[1], 3.)
        point, distance = self.leave(Shape(1, RECTANGLE, 3., 5., 30.), [2., 0., -15.])
        self.assertGreater(point[0], 3.)
        self.assertLessEqual(distance, 3.)

    def test_none_when_safe_or_when_nowhere_is(self):
        self.assertIsNone(safe_point([9., 0., 0.], [Placed(Shape(1, CIRCLE, 5.), ORIGIN, 0., 0., 9.)]))
        self.assertIsNone(safe_point(ORIGIN, []))
        self.assertIsNone(safe_point(ORIGIN, [Placed(Shape(1, CIRCLE, 60.), ORIGIN, 0., 0., 9.)]))

    def test_second_telegraph_preference_and_unengaged_creatures(self):
        circle = Placed(Shape(1, CIRCLE, 4.), ORIGIN, 0., 0., 9.)
        self.assertGreater(safe_point(ORIGIN, [circle], prefer_near=[30., 0., 0.])[0], 4.)
        both = [circle, Placed(Shape(2, CIRCLE, 4.), [6., 0., 0.], 0., 0., 9.)]
        point = safe_point(ORIGIN, both, prefer_near=[30., 0., 0.])
        for area in both:
            self.assertGreater(math.dist(point, area.pos), 5.)
        point = safe_point(ORIGIN, [circle], prefer_near=[30., 0., 0.], avoid=[[10., 0., 0.]])
        self.assertGreaterEqual(math.dist(point, [10., 0., 0.]), 9.)
        crowd = [[x, 0., z] for x in range(-24, 25, 6) for z in range(-24, 25, 6)]
        self.assertIsNotNone(safe_point(ORIGIN, [circle], avoid=crowd))


class TelegraphsTest(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("b-1", "Companion [bot]", guid=1, pos=[0., 0., 3.])
        self.bot.units[3] = {"guid": 3, "kind": "creature", "stance": "hostile", "pos": ORIGIN, "hp": 1.}
        self.telegraphs = Telegraphs(Tables(
            {10: Shape(10, CIRCLE, 5.), 11: Shape(11, CIRCLE, 1., hidden=True), 12: Shape(12, CIRCLE, 5., end=3.)},
            {50: Timing(2., 2.), 51: Timing(0., 0.), 52: Timing(0., 4.)}))

    def see(self, now, *percepts):
        self.bot.apply(list(percepts))
        self.telegraphs.observe(self.bot, now)
        self.bot.events.clear()

    def cast(self, spell=50, rows=(10,), id=7, caster=3):
        return ["cast_start", caster, {"cast": id, "spell": spell, "target": 2,
                                       "telegraphs": [{"id": r, "pos": ORIGIN, "yaw": 0.} for r in rows]}]

    def test_timing_decides_whether_one_more_attack_fits(self):
        self.telegraphs.tables.timings[50] = Timing(4., 4.)
        self.see(0., self.cast())
        early = self.telegraphs.dodge(self.bot, 0.)
        self.assertEqual((early.preempt, early.intents), (False, []))
        late = self.telegraphs.dodge(self.bot, 2.6)
        self.assertTrue(late.preempt)
        self.assertEqual(late.intents, [("move_to", {"pos": late.pos, "interrupt": True})])
        self.assertGreater(late.pos[2], 5.)
        # On the way: no repeated intent, but still nothing else to do.
        self.bot.pos = [0., 0., 4.]
        self.assertEqual(self.telegraphs.dodge(self.bot, 2.9).intents, [])
        self.bot.pos = late.pos
        self.assertIsNone(self.telegraphs.dodge(self.bot, 3.2))
        self.assertTrue(self.telegraphs.danger(ORIGIN, 3.2))
        self.see(4.5)
        self.assertFalse(self.telegraphs.danger(ORIGIN, 4.5))

    def test_a_walk_that_was_refused_is_asked_again(self):
        self.telegraphs.tables.timings[50] = Timing(1.5, 1.5)
        self.see(0., self.cast())
        self.assertTrue(self.telegraphs.dodge(self.bot, 0.).intents)
        self.assertFalse(self.telegraphs.dodge(self.bot, .6).intents)
        self.assertTrue(self.telegraphs.dodge(self.bot, 1.1).intents)

    def test_no_walk_when_it_lands_first(self):
        self.telegraphs.tables.shapes[10] = Shape(10, CIRCLE, 15.)
        self.see(0., self.cast())
        self.assertIsNone(self.telegraphs.dodge(self.bot, 1.5))

    def test_ends_with_the_cast_its_caster_or_the_world(self):
        for end in (["cast_end", 7], ["dead", 3, True], ["leave", 3], ["world", 9, ORIGIN]):
            self.setUp()
            self.see(0., self.cast())
            self.assertEqual(len(self.telegraphs.active(0.)), 1)
            self.see(.3, end)
            self.assertEqual(self.telegraphs.active(.3), [])

    def test_ignores_friends_players_strangers_and_itself(self):
        self.bot.units[4] = dict(self.bot.units[3], guid=4, stance="friendly")
        self.bot.units[5] = dict(self.bot.units[3], guid=5, kind="player")
        for caster in (1, 4, 5, 99):
            self.see(0., self.cast(caster=caster))
        self.assertEqual(self.telegraphs.casts, {})

    def test_hidden_rows_are_the_hit_area(self):
        self.see(0., self.cast(rows=(10, 11)))
        self.assertEqual([a.shape.id for a in self.telegraphs.active(0.)], [11])

    def test_instants_channels_and_late_hits(self):
        self.see(0., self.cast(51))
        self.assertEqual(self.telegraphs.casts, {})
        self.see(0., self.cast(51, rows=(12,)))
        self.assertAlmostEqual(self.telegraphs.active(0.)[0].lands, 2.7)
        self.assertIsNone(self.telegraphs.casting(3, 0.))
        self.see(0., ["cast_end", 7], self.cast(52))
        self.assertTrue(self.telegraphs.dodge(self.bot, 0.).preempt)

    def test_casting_is_worth_an_interrupt(self):
        self.see(0., self.cast())
        self.assertEqual(self.telegraphs.casting(3, 0.).spell, 50)
        self.assertIsNone(self.telegraphs.casting(4, 0.))
        self.assertIsNone(self.telegraphs.casting(3, 1.5))

    def test_unknown_spells_count_only_when_they_draw(self):
        self.telegraphs = Telegraphs()
        self.see(0., self.cast(999, rows=()))
        self.assertIsNone(self.telegraphs.casting(3, 0.))
        self.see(0., self.cast(999))
        self.assertIsNotNone(self.telegraphs.casting(3, 0.))
        self.assertIsNone(self.telegraphs.dodge(self.bot, 0.))


class TablesTest(unittest.TestCase):
    def load(self, files):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as said:
            for name, content in files.items():
                Path(folder, name).write_text(content if isinstance(content, str) else json.dumps(content))
            return Tables.load(folder), said.getvalue()

    def test_missing_or_broken_files_only_disable_dodging(self):
        for files in ({}, {"TelegraphDamage.json": "{", "spells.json": "[]", "Spell4Base.json": "3",
                           "SpellPhase.json": '{"spellphase": [{"ID": 1}, 5, null]}'}):
            tables, said = self.load(files)
            self.assertEqual((tables.shapes, tables.timings), ({}, {}))
            self.assertIn("TelegraphDamage.json", said)

    def test_shapes_and_timings_by_cast_method(self):
        tables, _ = self.load({
            "TelegraphDamage.json": {"telegraphdamage": [
                {"ID": 10, "damageShapeEnum": 4, "param00": 1.0, "param01": 7.0, "param02": 100.0,
                 "telegraphDamageFlags": 0x240, "telegraphTimeEndMs": 500}]},
            "Spell4Base.json": {"spell4base": [{"ID": 1, "castMethod": 0}, {"ID": 2, "castMethod": 1},
                                               {"ID": 3, "castMethod": 8}]},
            "SpellPhase.json": {"spellphase": [
                {"ID": 2, "spell4IdOwner": 23, "orderIndex": 1, "phaseDelay": 300},
                {"ID": 1, "spell4IdOwner": 23, "orderIndex": 0, "phaseDelay": 0},
                {"ID": 3, "spell4IdOwner": 23, "orderIndex": 2, "phaseDelay": 500}]},
            "spells.json": {"spells": [
                # Channel columns count for channels only.
                {"id": 21, "base_spell_id": 1, "cast_time": 2000, "channel_max_time": 6000, "channel_pulse_time": 1000},
                {"id": 22, "base_spell_id": 2, "cast_time": 0, "channel_initial_delay": 250,
                 "channel_max_time": 2500, "channel_pulse_time": 500},
                {"id": 23, "base_spell_id": 3, "cast_time": 0}]}})
        self.assertEqual(tables.shapes, {10: Shape(10, CONE, 1., 7., 100., True, .5)})
        self.assertEqual(tables.timings, {21: Timing(2., 2.), 22: Timing(.25, 2.5), 23: Timing(.3, .8)})


if __name__ == "__main__":
    unittest.main()
