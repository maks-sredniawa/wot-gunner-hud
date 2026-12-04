import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src', 'res', 'scripts', 'client', 'gui', 'mods'))

from gunner_hud import penetration
from gunner_hud.penetration import NO_DAMAGE, PEN, RICOCHET, UNKNOWN, Reading, Rules, Smoother, analyse, chance

MIN_PP, MAX_PP = 87.5, 112.5
AP, HEAT, HE = 'AP', 'HEAT', 'HE'


class _Obj(object):

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


def shell(kind=AP, loss=0.0, shield_penetration=False, max_damage=400.0):
    return _Obj(kind=kind, type=_Obj(piercingPowerLossFactorByDistance=loss, shieldPenetration=shield_penetration,
                                     maxDamage=max_damage))


def plate(armor, angle=0.0, dist=0.0, hp=True, part='hull', kind=1, once=False, use_angle=True, extra=None):
    return _Obj(dist=dist, hitAngleCos=math.cos(math.radians(angle)), compName=part,
                matInfo=_Obj(kind=kind, armor=armor, vehicleDamageFactor=1.0 if hp else 0.0, useHitAngle=use_angle,
                             collideOnceOnly=once, extra=extra))


def unconfigured(dist=0.0, kind=9):
    hit = plate(0.0, dist=dist, hp=False, kind=kind)
    hit.matInfo.armor = None
    return hit


def nothing(dist=0.0, part='hull'):
    return _Obj(dist=dist, hitAngleCos=1.0, compName=part, matInfo=None)


def rules(ricochet_angle=70.0, destructible=lambda _: True):
    ricochet_cos = math.cos(math.radians(ricochet_angle))
    return Rules(penetration_armor=lambda s, cos, mat: mat.armor / cos,
                 should_ricochet=lambda s, cos, mat: s.kind != HE and cos <= ricochet_cos,
                 has_penetration_loss=lambda kind: kind == HEAT,
                 is_destructible=destructible)


def read(hits, full_pp=200.0, the_shell=None, modern_he=False, **rule_args):
    return analyse(the_shell or shell(), hits, full_pp, MIN_PP, MAX_PP, rules(**rule_args), modern_he)


class ChanceTest(unittest.TestCase):

    def test_matches_the_reticle_colours_at_the_band_edges(self):
        self.assertEqual(chance(87.5, MIN_PP, MAX_PP), 1.0)
        self.assertEqual(chance(112.5, MIN_PP, MAX_PP), 0.0)
        self.assertAlmostEqual(chance(100.0, MIN_PP, MAX_PP), 0.5)


class AnalyseTest(unittest.TestCase):

    def test_flat_plate_reads_its_thickness_and_the_chance(self):
        reading = read([plate(200.0)])
        self.assertEqual((reading.outcome, reading.armor), (PEN, 200.0))
        self.assertAlmostEqual(reading.chance, 0.5)

    def test_angle_thickens_the_plate(self):
        reading = read([plate(100.0, angle=60.0)])
        self.assertAlmostEqual(reading.armor, 200.0)

    def test_spaced_armor_counts_towards_the_plate_behind_it(self):
        reading = read([plate(20.0, hp=False), plate(160.0, dist=0.5)])
        self.assertAlmostEqual(reading.armor, 180.0)
        self.assertAlmostEqual(reading.chance, chance(90.0, MIN_PP, MAX_PP))

    def test_a_track_with_nothing_behind_does_no_damage(self):
        reading = read([plate(20.0, hp=False, part='chassis')], destructible=lambda part: True)
        self.assertEqual((reading.outcome, reading.chance, reading.armor), (NO_DAMAGE, 0.0, 20.0))

    def test_a_shell_used_up_in_spaced_armor_does_no_damage(self):
        reading = read([plate(250.0, hp=False), plate(50.0, dist=0.5)])
        self.assertEqual((reading.outcome, reading.chance, reading.armor), (NO_DAMAGE, 0.0, 250.0))

    def test_steep_angle_ricochets(self):
        reading = read([plate(50.0, angle=75.0)])
        self.assertEqual((reading.outcome, reading.chance), (RICOCHET, 0.0))

    def test_a_layer_hit_once_only_is_skipped_on_later_hits(self):
        screen = plate(30.0, hp=False, kind=7, once=True)
        reading = read([screen, plate(30.0, hp=False, kind=7, once=True, dist=0.2), plate(170.0, dist=0.4)])
        self.assertAlmostEqual(reading.armor, 200.0)

    def test_modules_without_material_are_passed_through(self):
        self.assertEqual(read([nothing(), plate(100.0, dist=0.3)]).chance, 1.0)

    def test_unconfigured_armor_is_unknown(self):
        hit = plate(100.0)
        hit.matInfo.armor = None
        self.assertEqual(read([hit]), Reading(None, None, UNKNOWN, False))

    def test_walks_past_unconfigured_armor_to_the_plate_behind(self):
        reading = read([unconfigured(), plate(200.0, dist=0.3)])
        self.assertEqual((reading.outcome, reading.armor), (PEN, 200.0))
        self.assertAlmostEqual(reading.chance, 0.5)

    def test_unconfigured_armor_stays_unknown_where_the_plate_behind_stops_the_shell(self):
        self.assertEqual(read([unconfigured(), plate(300.0, dist=0.3)]).outcome, UNKNOWN)

    def test_unconfigured_armor_stays_unknown_through_a_ricochet(self):
        self.assertEqual(read([unconfigured(), plate(50.0, angle=75.0, dist=0.3)]).outcome, UNKNOWN)

    def test_a_module_behind_unconfigured_armor_turns_it_back_into_no_damage(self):
        self.assertEqual(read([unconfigured(), nothing(dist=0.3)]).outcome, NO_DAMAGE)

    def test_a_module_reached_behind_unconfigured_armor_turns_it_back_into_no_damage(self):
        reading = read([unconfigured(), plate(20.0, dist=0.3, hp=False, extra='engine')])
        self.assertEqual(reading.outcome, NO_DAMAGE)

    def test_an_ap_shell_can_ricochet_off_a_later_plate(self):
        reading = read([plate(10.0, hp=False), plate(50.0, angle=75.0, dist=0.5)])
        self.assertEqual(reading.outcome, RICOCHET)

    def test_heat_loses_power_across_the_gap(self):
        heat = shell(HEAT, loss=0.1)
        reading = read([plate(20.0, hp=False), plate(100.0, dist=1.02)], full_pp=200.0, the_shell=heat)
        # 1 m of air behind the 20 mm screen costs 10% of the 180 mm left.
        self.assertAlmostEqual(reading.armor, 200.0 * (100.0 + (100.0 - 162.0) / 200.0 * 100.0) / 100.0)

    def test_heat_does_not_ricochet_after_the_first_layer(self):
        heat = shell(HEAT, loss=0.0)
        reading = read([plate(20.0, hp=False), plate(40.0, angle=75.0, dist=0.5)], the_shell=heat)
        self.assertEqual(reading.outcome, PEN)

    def test_out_of_range_shell_does_no_damage(self):
        self.assertEqual(read([plate(100.0)], full_pp=0.0).outcome, NO_DAMAGE)

    def test_stops_at_parts_that_cannot_be_destroyed(self):
        reading = read([plate(50.0, part='wall')], destructible=lambda part: part != 'wall')
        self.assertEqual(reading.outcome, NO_DAMAGE)


class ModernHeTest(unittest.TestCase):

    def test_reaching_hp_armor_through_nothing_is_sure_when_thin(self):
        reading = read([plate(50.0)], full_pp=100.0, the_shell=shell(HE, shield_penetration=True), modern_he=True)
        self.assertEqual((reading.outcome, reading.chance, reading.is_he), (PEN, 1.0, True))

    def test_screens_cost_three_times_their_armor(self):
        he = shell(HE, shield_penetration=True)
        reading = read([plate(10.0, hp=False), plate(40.0, dist=0.3)], full_pp=100.0, the_shell=he, modern_he=True)
        self.assertAlmostEqual(reading.armor, 70.0)

    def test_without_shield_penetration_a_screen_stops_it(self):
        he = shell(HE, shield_penetration=False)
        reading = read([plate(10.0, hp=False), plate(40.0, dist=0.3)], full_pp=100.0, the_shell=he, modern_he=True)
        self.assertEqual((reading.outcome, reading.is_he), (NO_DAMAGE, True))


def reading(chance_value, armor, outcome=PEN):
    return Reading(chance_value, armor, outcome, False)


class SmootherTest(unittest.TestCase):

    def setUp(self):
        self.smoother = Smoother()

    def test_small_changes_keep_the_shown_reading(self):
        first = self.smoother.update(reading(0.5, 200.0), 0.0)
        self.assertIs(self.smoother.update(reading(0.52, 203.0), 0.1), first)

    def test_a_worse_reading_shows_at_once(self):
        self.smoother.update(reading(0.9, 150.0), 0.0)
        self.assertEqual(self.smoother.update(reading(0.2, 230.0), 0.1).chance, 0.2)

    def test_a_better_reading_waits_until_it_has_held(self):
        self.smoother.update(reading(0.2, 230.0), 0.0)
        self.assertEqual(self.smoother.update(reading(0.9, 150.0), 0.1).chance, 0.2)
        self.assertEqual(self.smoother.update(reading(0.9, 150.0), 0.3).chance, 0.2)
        self.assertEqual(self.smoother.update(reading(0.9, 150.0), 0.4).chance, 0.9)

    def test_a_new_kind_of_reading_shows_at_once(self):
        self.smoother.update(reading(0.5, 200.0), 0.0)
        self.assertEqual(self.smoother.update(reading(0.0, None, RICOCHET), 0.1).outcome, RICOCHET)

    def test_lingers_briefly_after_leaving_the_target(self):
        self.smoother.update(reading(0.5, 200.0), 0.0)
        self.assertIsNotNone(self.smoother.update(None, 0.3))
        self.assertIsNone(self.smoother.update(None, 0.5))

    def test_counts_how_long_a_sure_penetration_has_held(self):
        self.smoother.update(reading(1.0, 90.0), 1.0)
        self.smoother.update(reading(1.0, 92.0), 1.5)
        self.assertAlmostEqual(self.smoother.full_for(1.5), 0.5)
        self.smoother.update(reading(0.3, 200.0), 1.6)
        self.assertEqual(self.smoother.full_for(1.6), 0.0)


if __name__ == '__main__':
    unittest.main()
