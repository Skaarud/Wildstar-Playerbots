import math
import unittest

if __package__:
    from .botlink import Bot, Result
    from .link import LinkBot
    from .medic import (ACTUATORS_SHORT, BARRIER, CRISIS_WAVE, DISCHARGE, EMISSION, FLASH, FOCUS_SHORT, GAMMA_RAYS,
                        MENDING_PROBES, PARALYTIC_SURGE, TRIAGE, Medic, _covers, desired_bar)
else:
    from botlink import Bot, Result
    from link import LinkBot
    from medic import (ACTUATORS_SHORT, BARRIER, CRISIS_WAVE, DISCHARGE, EMISSION, FLASH, FOCUS_SHORT, GAMMA_RAYS,
                       MENDING_PROBES, PARALYTIC_SURGE, TRIAGE, Medic, _covers, desired_bar)

HEALS = {TRIAGE, CRISIS_WAVE, MENDING_PROBES, EMISSION, FLASH}


class MedicTest(unittest.TestCase):
    """The healer stands at the origin, the leader 6 m away along x."""

    def setUp(self):
        self.bot = Bot("b-1", "Healer [bot]", guid=1, world=123, level=10,
                       group={"leader": 20, "members": [{"character": 10, "name": "Healer [bot]"},
                                                        {"character": 20, "name": "Lead Er"},
                                                        {"character": 30, "name": "Tank [bot]"}]})
        self.bar(*HEALS, DISCHARGE, PARALYTIC_SURGE)
        self.leader = {"guid": 2, "kind": "player", "name": "Lead Er", "pos": [6., 0., 0.], "hp": 1.0}
        self.medic = Medic()

    def bar(self, *spells):
        self.slots = {spell: slot for slot, spell in enumerate(sorted(spells))}
        self.bot.abilities = {slot: spell.base for spell, slot in self.slots.items()}

    def unit(self, guid, pos, **changes):
        self.bot.units[guid] = {"guid": guid, "pos": pos, "hp": 1.0, **changes}
        return self.bot.units[guid]

    def ally(self, guid=3, pos=None, hp=1.0, name="Tank [bot]", **changes):
        return self.unit(guid, pos or [7., 0., 1.], kind="player", name=name, stance="friendly", hp=hp, **changes)

    def creature(self, guid=9, pos=None, **changes):
        return self.unit(guid, pos or [8., 0., 0.], **{"kind": "creature", "stance": "hostile", **changes})

    def tick(self, now=0., mode="assist", visible=True):
        intents = self.medic.step(self.bot, self.leader if visible else None, mode, now)
        self.bot.events.clear()
        return intents

    def cast(self, spell, face=None, target=None):
        press = ("cast", {"slot": self.slots[spell], **({"target": target} if target else {})})
        return [("face", {"target": face}), press] if face else [press]

    def refuse(self, now, why, code=None):
        self.medic.result("cast", Result(False, "cast_refused", {"why": why, "code": code}), now)

    # -- healing

    def test_heals_the_lowest_ally_first(self):
        self.leader["hp"] = 0.65
        self.ally(hp=0.3)
        self.assertEqual(self.tick(), self.cast(TRIAGE, face=3))
        self.bot.units[3]["hp"] = 1.0
        self.assertEqual(self.tick(0.3), [])
        self.assertEqual(self.tick(1.5), self.cast(TRIAGE, face=2))

    def test_does_not_heal_at_full_health_or_outside_the_group(self):
        self.ally(4, hp=0.2, name="Stranger")
        self.ally(5, hp=0.0)
        self.assertEqual(self.tick(), [])
        self.leader["hp"] = 0.95
        self.assertEqual(self.tick(0.3), [])
        self.leader["hp"] = None
        self.assertEqual(self.tick(0.6), [])

    def test_group_heal_when_several_are_hurt(self):
        self.leader["hp"], self.bot.hp = 0.6, 0.75
        self.ally(hp=0.7)
        self.assertEqual(self.tick(), self.cast(CRISIS_WAVE, face=2))

    def test_group_heal_faces_where_it_reaches_most(self):
        self.bar(EMISSION)
        self.leader.update(hp=0.5, pos=[-8., 0., 0.])
        self.ally(3, [10., 0., 0.], hp=0.6)
        self.ally(4, [10., 0., 1.], hp=0.6, name="Lead Er")
        self.assertEqual(self.tick(), self.cast(EMISSION, face=3))

    def test_urgent_single_ally_comes_before_the_group(self):
        self.leader["hp"] = 0.75
        self.ally(hp=0.2)
        self.assertEqual(self.tick(), self.cast(TRIAGE, face=3))
        self.bar(*HEALS, BARRIER)
        self.assertEqual(self.tick(2.), self.cast(BARRIER, face=3))

    def test_tops_up_with_probes_then_the_builder(self):
        self.leader["hp"] = 0.85
        self.assertEqual(self.tick(), self.cast(MENDING_PROBES, face=2))
        self.bot.cooldowns[MENDING_PROBES.spell4] = 12.
        self.assertEqual(self.tick(1.5), self.cast(EMISSION, face=2))

    def test_self_preservation_turns_triage_on_itself(self):
        self.bot.hp = 0.3
        self.assertEqual(self.tick(), self.cast(TRIAGE))
        self.leader["hp"] = 0.6
        face, press = self.tick(2.)
        yaw = face[1]["yaw"]
        self.assertAlmostEqual(-math.sin(yaw), -1.0)  # facing -x, away from the leader
        self.assertEqual([press], self.cast(TRIAGE))
        self.bar(EMISSION)
        self.assertEqual(self.tick(4.), self.cast(EMISSION, face=2))

    def test_stands_still_before_and_during_a_heal(self):
        self.leader["pos"] = [14., 0., 0.]
        self.assertEqual(self.tick(), [("move_to", {"pos": [6., 0., 0.]})])
        self.leader["hp"] = 0.5
        self.assertEqual(self.tick(0.3), [("stop", {})])
        self.assertEqual(self.tick(0.6), self.cast(TRIAGE, face=2))
        self.leader["pos"] = [18., 0., 0.]
        self.assertEqual(self.tick(0.9), [])

    def test_walks_to_a_hurt_member_out_of_reach(self):
        self.bar(EMISSION)
        self.ally(3, [0., 0., 18.], hp=0.5)
        self.assertEqual(self.tick(), [("move_to", {"pos": [0., 0., 6.]})])

    # -- refusals

    def test_empty_actuators_fall_back_to_focus_heals_then_retry(self):
        self.bar(CRISIS_WAVE, EMISSION)
        self.leader["hp"] = 0.6
        self.assertEqual(self.tick(), self.cast(CRISIS_WAVE, face=2))
        self.refuse(0.1, "no_resource", ACTUATORS_SHORT)
        self.assertEqual(self.tick(0.3), [])
        self.assertEqual(self.tick(0.6), self.cast(EMISSION, face=2))
        self.assertEqual(self.tick(2.1), self.cast(EMISSION, face=2))
        self.assertEqual(self.tick(4.2), self.cast(CRISIS_WAVE, face=2))

    def test_short_focus_rules_out_dearer_heals_only(self):
        self.leader["hp"] = 0.6
        self.assertEqual(self.tick(), self.cast(TRIAGE, face=2))
        self.refuse(0.1, "no_resource", FOCUS_SHORT)
        self.assertEqual(self.tick(0.6), self.cast(EMISSION, face=2))
        self.refuse(0.7, "no_resource")  # no code: nothing cheaper is left
        self.assertEqual(self.tick(1.2), [])

    def test_spent_triage_charges_back_off(self):
        self.leader["hp"] = 0.6
        self.tick()
        self.refuse(0.1, "no_charges")
        self.assertEqual(self.tick(0.6), self.cast(CRISIS_WAVE, face=2))
        self.assertEqual(self.tick(5.2), self.cast(TRIAGE, face=2))

    def test_known_focus_and_actuators_are_not_guessed(self):
        old = self.bot
        self.bot = LinkBot("b-1", "Healer [bot]", guid=1, world=123, level=10, group=old.group, abilities=old.abilities)
        self.leader["hp"] = 0.6
        self.bot.resources = {"class": (0.67, 4.0), "focus": (50.0, 1000.0)}
        self.assertEqual(self.tick(), self.cast(TRIAGE, face=2))
        self.bot.apply([["resource", "focus", 20.0, 1000.0], ["resource", "class", 4.0, 4.0]])
        self.assertEqual(self.tick(2.), self.cast(EMISSION, face=2))
        self.bot.apply([["resource", "focus", 5.0, 1000.0]])
        self.assertEqual(self.tick(4.), [])
        self.bar(DISCHARGE, GAMMA_RAYS)
        self.leader["hp"] = 1.0
        self.creature(target=2)
        self.assertEqual(self.tick(6.), self.cast(GAMMA_RAYS, face=9, target=9))
        self.bot.apply([["resource", "class", 1.67, 4.0]])
        self.assertEqual(self.tick(8.), self.cast(DISCHARGE, face=9, target=9))

    # -- fighting

    def test_no_damage_or_interrupt_in_follow_mode(self):
        self.creature(target=2, combat=True)
        self.bot.apply([["cast_start", 9, {"cast": 77}]])
        self.assertEqual(self.tick(mode="follow"), [])
        self.leader["hp"] = 0.6
        self.assertEqual(self.tick(0.3, mode="follow"), self.cast(TRIAGE, face=2))

    def test_never_attacks_unengaged_creatures(self):
        self.creature()
        self.leader["target"] = 9
        self.bot.apply([["cast_start", 9, {"cast": 77}]])
        self.assertEqual(self.tick(), [])
        self.assertEqual(self.tick(0.3, mode="attack"), [])
        self.bot.apply([["damage", 9, {"by": 2, "amount": 5}]])
        self.bot.apply([["cast_end", 77]])
        self.assertEqual(self.tick(0.6), self.cast(DISCHARGE, face=9, target=9))

    def test_holds_damage_that_would_pull_a_bystander(self):
        self.creature(target=2)
        self.creature(10, [12., 0., 2.], stance="neutral")
        self.assertEqual(self.tick(), [])
        self.bot.units[10]["pos"] = [-6., 0., 0.]
        self.assertEqual(self.tick(0.3), self.cast(DISCHARGE, face=9, target=9))

    def test_level_one_bar_deals_damage_only(self):
        self.bar(DISCHARGE, GAMMA_RAYS, PARALYTIC_SURGE)
        self.leader["hp"] = 0.2
        self.assertEqual(self.tick(), [])
        self.creature(target=2)
        self.assertEqual(self.tick(0.3), self.cast(GAMMA_RAYS, face=9, target=9))
        for now in (2., 4.):
            self.assertEqual(self.tick(now), self.cast(DISCHARGE, face=9, target=9))
        self.assertEqual(self.tick(6.), self.cast(GAMMA_RAYS, face=9, target=9))
        self.refuse(6.1, "no_resource", ACTUATORS_SHORT)
        self.assertEqual(self.tick(6.6), self.cast(DISCHARGE, face=9, target=9))

    def test_empty_bar_uses_and_clears_the_default_attack(self):
        self.bot.abilities.clear()
        self.creature(target=2)
        self.assertEqual(self.tick()[-1], ("attack", {"target": 9}))
        self.assertEqual(self.tick(0.3, mode="follow"), [("target", {"target": None})])

    def test_interrupts_an_engaged_caster(self):
        self.creature(target=2)
        self.leader["hp"] = 0.8
        self.bot.apply([["cast_start", 9, {"cast": 77, "spell": 5}]])
        self.assertEqual(self.tick(), self.cast(PARALYTIC_SURGE, face=9, target=9))
        self.bot.cooldowns[PARALYTIC_SURGE.spell4] = 25.
        self.assertEqual(self.tick(1.5), self.cast(MENDING_PROBES, face=2))

    def test_no_interrupt_on_an_unstoppable_caster(self):
        for armor, spell in ((-1, DISCHARGE), (3, DISCHARGE), (1, PARALYTIC_SURGE)):
            self.setUp()
            self.creature(target=2, interrupt_armor=armor)
            self.bot.apply([["cast_start", 9, {"cast": 77}]])
            self.assertEqual(self.tick(), self.cast(spell, face=9, target=9))

    def test_finished_casts_are_not_interrupted_and_urgent_heals_come_first(self):
        self.creature(target=2)
        self.bot.apply([["cast_start", 9, {"cast": 77}], ["cast_end", 77]])
        self.assertEqual(self.tick(), self.cast(DISCHARGE, face=9, target=9))
        self.bot.apply([["cast_start", 9, {"cast": 78}]])
        self.leader["hp"] = 0.2
        self.assertEqual(self.tick(2.), self.cast(TRIAGE, face=2))

    def test_brings_an_attacker_to_the_leader(self):
        self.creature(pos=[-3., 0., 0.], target=1, combat=True)
        self.assertEqual(self.tick(mode="follow"), [("move_to", {"pos": [3.5, 0., 0.]})])
        self.bot.pos = [3.5, 0., 0.]
        self.assertEqual(self.tick(1., mode="follow"), [])

    # -- following and resets

    def test_follows_behind_the_melee_line(self):
        self.leader["pos"] = [10., 0., 0.]
        self.assertEqual(self.tick(), [("move_to", {"pos": [4., 0., 0.]})])
        self.bot.pos = [4., 0., 0.]
        self.assertEqual(self.tick(1.), [])
        # Out of view it walks on to where the leader was, like the Warrior.
        self.assertEqual(self.tick(1.3, visible=False), [("move_to", {"pos": [10., 0., 0.]})])
        self.assertTrue(self.medic.may_trail(self.bot))
        self.assertEqual(self.tick(1.6, "stay", visible=False), [("stop", {})])

    def test_stay_stops_and_does_nothing(self):
        self.leader["pos"] = [20., 0., 0.]
        self.assertTrue(self.tick())
        self.leader["hp"] = 0.3
        self.creature(target=2)
        self.assertEqual(self.tick(0.3, mode="stay"), [("stop", {})])
        self.assertEqual(self.tick(0.6, mode="stay"), [])

    def test_dead_healer_and_parked_healer_do_nothing(self):
        self.leader["hp"] = 0.3
        self.bot.dead = True
        self.assertEqual(self.tick(), [])
        self.bot.dead, self.bot.tier = False, "parked"
        self.assertEqual(self.tick(0.3), [])

    def test_world_change_resets_state(self):
        self.leader["hp"] = 0.6
        self.tick()
        self.refuse(0.1, "no_charges")
        self.creature(target=2)
        self.bot.apply([["world", 124, [0., 0., 0.]]])
        self.assertEqual(self.tick(0.2), self.cast(TRIAGE, face=2))
        self.assertEqual((self.medic.world, self.medic.blocked, self.medic.engaged), (124, {}, {}))

    # -- data

    def test_desired_bar_fits_the_open_slots(self):
        self.assertEqual(desired_bar(3), [s.base for s in (DISCHARGE, PARALYTIC_SURGE, GAMMA_RAYS)])
        self.assertEqual(desired_bar(6), [s.base for s in (DISCHARGE, EMISSION, CRISIS_WAVE, MENDING_PROBES,
                                                           PARALYTIC_SURGE)])
        self.assertIn(TRIAGE.base, desired_bar(9))
        self.assertIn(FLASH.base, desired_bar(10))
        self.assertIn(BARRIER.base, desired_bar(14))
        self.assertEqual([len(desired_bar(n)) for n in (1, 4, 6, 7, 9, 10, 50)], [3, 3, 5, 6, 7, 8, 8])

    def test_shapes(self):
        here, aim = [0., 0., 0.], [0., 0., 5.]
        self.assertTrue(_covers(TRIAGE, here, aim, [2., 0., 20.]))
        self.assertFalse(_covers(TRIAGE, here, aim, [6., 0., 20.]))
        self.assertTrue(_covers(CRISIS_WAVE, here, aim, [0., 0., 27.]))
        self.assertFalse(_covers(CRISIS_WAVE, here, aim, [0., 0., -16.]))
        self.assertTrue(_covers(MENDING_PROBES, here, aim, [0., 0., -20.]))
        self.assertFalse(_covers(BARRIER, here, aim, [0., 0., -2.]))


if __name__ == "__main__":
    unittest.main()
