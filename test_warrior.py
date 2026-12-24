import unittest

if __package__:
    from .botlink import Bot
    from .link import LinkBot, open_slots
    from .telegraphs import Shape, Tables, Telegraphs, Timing
    from .warrior import (ATOMIC_SURGE, KICK, LEAP, LEVELS, MENACING_STRIKE, RAMPAGE, RELENTLESS_STRIKES,
                          SAVAGE_STRIKE, WHIRLWIND, Warrior, clear_to_hit, desired_bar)
else:
    from botlink import Bot
    from link import LinkBot, open_slots
    from telegraphs import Shape, Tables, Telegraphs, Timing
    from warrior import (ATOMIC_SURGE, KICK, LEAP, LEVELS, MENACING_STRIKE, RAMPAGE, RELENTLESS_STRIKES,
                         SAVAGE_STRIKE, WHIRLWIND, Warrior, clear_to_hit, desired_bar)

SLOTS = {4: RELENTLESS_STRIKES, 2: RAMPAGE, 0: KICK}
SLOW, INSTANT = 50, 51


class WarriorTest(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("b-1", "Companion [bot]", guid=1, abilities=dict(SLOTS))
        self.warrior = Warrior()
        self.casts = Telegraphs(Tables({9: Shape(9, 0, 3.)}, {SLOW: Timing(2., 2.), INSTANT: Timing(0., 0.)}))
        self.creature()

    def creature(self, guid=3, pos=None, **changes):
        self.bot.units[guid] = {"guid": guid, "kind": "creature", "pos": pos or [2.4, 0., 0.],
                                "hp": 1.0, "stance": "hostile", **changes}

    def enemy_casts(self, now=0., caster=3, spell=SLOW):
        self.bot.apply([["cast_start", caster, {"cast": 70 + caster, "spell": spell, "target": 2, "telegraphs": []}]])
        self.casts.observe(self.bot, now)
        self.bot.events.clear()

    def tick(self, now=0., engaged=(), ok=True, **answer):
        """The ability pressed, after checking the shape of the intents. ok=None: no answer reported."""
        intents = self.warrior.step(self.bot, 3, now, engaged, 2, self.casts)
        if not intents:
            return None
        (face, at), (intent, fields) = intents
        self.assertEqual((face, at["target"]), ("face", fields["target"]))
        if ok is not None:
            self.warrior.result(ok, now=now, **answer)
        self.target = fields["target"]
        return "attack" if intent == "attack" else self.bot.abilities[fields["slot"]]

    def test_kick_answers_a_cast_and_nothing_else(self):
        self.assertEqual(self.tick(), RELENTLESS_STRIKES)
        self.enemy_casts(.1, spell=INSTANT)
        self.assertIsNone(self.tick(.2))
        self.enemy_casts(.3)
        # Kick is outside the global cooldown, both ways.
        self.assertEqual(self.tick(.4), KICK)
        self.assertEqual(self.tick(.9), RELENTLESS_STRIKES)
        self.enemy_casts(5.)
        self.assertNotEqual(self.tick(5.), KICK)
        self.enemy_casts(21.)
        self.assertEqual(self.tick(21.), KICK)

    def test_kick_obeys_the_cooldown_percept_and_the_time_left(self):
        self.bot.cooldowns[58591] = 9.
        self.enemy_casts()
        self.assertEqual(self.tick(), RELENTLESS_STRIKES)
        self.bot.cooldowns.clear()
        self.assertEqual(self.tick(1.5), RELENTLESS_STRIKES)  # Kick would land too late

    def test_kick_helps_the_leader_but_ignores_other_fights(self):
        self.creature(4, [0., 0., 4.], target=2)
        self.enemy_casts(caster=4)
        self.assertEqual((self.tick(engaged={4}), self.target), (KICK, 4))
        self.setUp()
        self.creature(4, [0., 0., 4.], target=88)
        self.enemy_casts(caster=4)
        self.assertEqual(self.tick(), RELENTLESS_STRIKES)
        self.setUp()
        self.creature(4, [0., 0., 12.], target=2)
        self.enemy_casts(caster=4)
        self.assertEqual(self.tick(engaged={4}), RELENTLESS_STRIKES)

    def test_two_builders_then_four_taps_then_builders_again(self):
        pressed = [self.tick(t * .9) for t in range(8)]
        self.assertEqual(pressed, [RELENTLESS_STRIKES] * 2 + [RAMPAGE] * 4 + [RELENTLESS_STRIKES] * 2)
        self.assertEqual(self.tick(13.), RAMPAGE)

    def test_presses_are_paced_by_the_global_cooldown(self):
        self.assertEqual(self.tick(), RELENTLESS_STRIKES)
        self.assertIsNone(self.tick(.6))
        self.assertEqual(self.tick(.9), RELENTLESS_STRIKES)
        self.assertEqual(self.tick(1.8), RAMPAGE)
        self.assertEqual(self.tick(2.4), RAMPAGE)

    def test_rampage_window_closes(self):
        for t in (0., .9, 1.8):
            self.tick(t)
        self.bot.cooldowns[58524] = 14.
        self.assertEqual(self.tick(6.), RELENTLESS_STRIKES)

    def test_no_resource_goes_back_to_building(self):
        self.tick(0.)
        self.tick(.9)
        self.assertEqual(self.tick(1.8, ok=False, reason="cast_refused", why="no_resource"), RAMPAGE)
        self.assertEqual([self.tick(t) for t in (1.8, 2.7, 3.6)],
                         [RELENTLESS_STRIKES, RELENTLESS_STRIKES, RAMPAGE])

    def test_refused_presses_do_not_count(self):
        self.assertEqual(self.tick(0., ok=False, reason="casting"), RELENTLESS_STRIKES)
        self.assertIsNone(self.tick(.2))
        self.assertEqual([self.tick(t) for t in (.3, 1.2, 2.1)], [RELENTLESS_STRIKES, RELENTLESS_STRIKES, RAMPAGE])
        # A refused tap is pressed again: all four still come.
        self.assertEqual(self.tick(2.8, ok=False, reason="no_answer"), RAMPAGE)
        self.assertEqual([self.tick(t) for t in (3.2, 3.9, 4.6, 5.3)], [RAMPAGE] * 3 + [RELENTLESS_STRIKES])

    def test_cooldown_and_broken_slots_are_left_alone(self):
        self.tick(0.)
        self.tick(.9)
        self.assertEqual(self.tick(1.8, ok=False, reason="cast_refused", why="cooldown"), RAMPAGE)
        self.assertEqual(self.tick(2.2), RELENTLESS_STRIKES)
        self.assertEqual(self.tick(3.1, ok=False, reason="empty_slot"), RAMPAGE)
        self.assertEqual(self.tick(4.5), RELENTLESS_STRIKES)
        self.assertEqual(self.tick(6., ok=False, reason="yield_to_player"), RELENTLESS_STRIKES)
        self.assertIsNone(self.tick(6.9))

    def test_works_without_reported_answers(self):
        pressed = [self.tick(t * .9, ok=None) for t in range(6)]
        self.assertEqual(pressed, [RELENTLESS_STRIKES] * 2 + [RAMPAGE] * 4)

    def test_no_cleave_into_unengaged_creatures(self):
        self.creature(4, [4., 0., 1.], stance="neutral")
        self.enemy_casts()
        self.assertIsNone(self.tick())
        self.assertEqual(self.tick(engaged={4}), KICK)
        self.bot.units[4]["pos"] = [0., 0., -4.]
        self.assertEqual(self.tick(.3), RELENTLESS_STRIKES)
        for harmless in ({"stance": "friendly"}, {"dead": True}, {"kind": "player"}):
            self.creature(4, [4., 0., 1.], **harmless)
            self.assertTrue(clear_to_hit(self.bot, self.bot.units[3], ()))

    def test_whirlwind_needs_three_engaged_and_a_clear_circle(self):
        self.bot.abilities[5] = WHIRLWIND
        self.creature(4, [0., 0., 3.])
        self.creature(5, [-3., 0., 0.])
        for t in (0., .9):
            self.assertEqual(self.tick(t, engaged={4, 5}), RELENTLESS_STRIKES)
        self.creature(6, [0., 0., -8.])
        self.assertEqual(self.tick(1.8, engaged={4, 5}), RAMPAGE)
        self.setUp()
        self.bot.abilities[5] = WHIRLWIND
        self.creature(4, [0., 0., 3.])
        for t in (0., .9):
            self.tick(t, engaged={4})
        self.creature(5, [-3., 0., 0.])
        self.assertEqual(self.tick(1.8, engaged={4, 5}), WHIRLWIND)
        # Another press would end the channel.
        self.assertIsNone(self.tick(3.9, engaged={4, 5}))

    def test_atomic_surge_only_as_tank(self):
        self.bot.abilities[5] = ATOMIC_SURGE
        self.assertEqual(self.tick(), RELENTLESS_STRIKES)
        self.warrior = Warrior("tank")
        self.creature(4, [-10., 0., 0.])
        self.assertEqual(self.tick(), RELENTLESS_STRIKES)
        self.assertEqual(self.tick(1., engaged={4}), ATOMIC_SURGE)

    def test_menacing_strike_heals_a_hurt_warrior(self):
        self.bot.abilities[5] = MENACING_STRIKE
        self.assertEqual(self.tick(), RELENTLESS_STRIKES)
        self.bot.hp = .4
        self.assertEqual(self.tick(1.), MENACING_STRIKE)
        self.bot.hp = 1.
        self.warrior = Warrior("tank")
        self.assertEqual(self.tick(3.), MENACING_STRIKE)

    def test_savage_strike_builds_first(self):
        self.bot.abilities[5] = SAVAGE_STRIKE
        self.assertEqual([self.tick(t) for t in (0., 1.4)], [SAVAGE_STRIKE, RELENTLESS_STRIKES])
        self.assertEqual(self.tick(2.3), RAMPAGE)

    def test_leap_is_opt_in_and_never_lands_on_strangers(self):
        self.bot.abilities[5] = LEAP
        self.creature(3, [20., 0., 0.])
        self.assertEqual(self.warrior.gap_close(self.bot, 3, 0.), [])
        self.warrior = Warrior(leap=True)
        self.creature(4, [24., 0., 0.])
        self.assertEqual(self.warrior.gap_close(self.bot, 3, 0.), [])
        self.assertEqual(self.warrior.gap_close(self.bot, 3, 0., {4}),
                         [("face", {"target": 3}), ("cast", {"slot": 5, "target": 3})])
        self.creature(3, [10., 0., 0.])
        self.assertEqual(self.warrior.gap_close(self.bot, 3, 30., {4}), [])

    def test_default_attack_when_the_bar_is_empty_and_nothing_at_the_dead(self):
        self.bot.abilities.clear()
        self.assertEqual([self.tick(0.), self.tick(.3), self.tick(.9)], ["attack", None, "attack"])
        self.creature(dead=True)
        self.assertIsNone(self.tick(3.))
        self.assertEqual(self.warrior.step(self.bot, 99, 9.), [])


    def test_known_energy_replaces_the_estimate(self):
        self.bot = LinkBot("b-1", "Companion [bot]", guid=1, abilities=dict(SLOTS), resources={"class": (250., 1000.)})
        self.creature()
        self.assertEqual(self.tick(), RAMPAGE)
        self.setUp()
        self.bot = LinkBot("b-1", "Companion [bot]", guid=1, abilities=dict(SLOTS), resources={"class": (0., 1000.)})
        self.creature()
        self.assertEqual([self.tick(t * .9) for t in range(4)], [RELENTLESS_STRIKES] * 4)
        self.bot.apply([["resource", "class", 720., 1000.]])
        self.assertEqual(self.tick(4., ok=False, reason="cast_refused", why="no_resource"), RAMPAGE)
        self.assertEqual(self.tick(4.1), RELENTLESS_STRIKES)  # does not hammer at a refusal
        self.assertEqual(self.tick(5.), RAMPAGE)

    def test_kick_is_not_wasted_on_interrupt_armor(self):
        for armor, pressed in ((-1, RELENTLESS_STRIKES), (2, RELENTLESS_STRIKES), (1, KICK), (0, KICK)):
            self.setUp()
            self.bot.units[3]["interrupt_armor"] = armor
            self.enemy_casts()
            self.assertEqual(self.tick(), pressed)

    def test_desired_bar_fits_level_and_slots(self):
        self.assertEqual(desired_bar(3), [RELENTLESS_STRIKES, RAMPAGE, KICK])
        self.assertIn(WHIRLWIND, desired_bar(5))
        self.assertNotIn(ATOMIC_SURGE, desired_bar(6))
        self.assertIn(ATOMIC_SURGE, desired_bar(6, "tank"))
        for role in ("dps", "tank"):
            self.assertEqual(set(desired_bar(50, role)), set(LEVELS))
            for level in range(1, 51):
                bar = desired_bar(level, role)
                self.assertLessEqual(len(bar), open_slots(level))
                self.assertTrue(all(LEVELS[base] <= level for base in bar))


if __name__ == "__main__":
    unittest.main()
