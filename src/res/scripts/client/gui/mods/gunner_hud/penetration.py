"""Port of the client's reticle shot result (AvatarInputHandler.gun_marker_ctrl._CrosshairShotResults, 2.4.2.0),
returning the numbers behind the reticle's colour instead of the colour."""
from __future__ import division

from collections import namedtuple

PEN = 'pen'
RICOCHET = 'ricochet'
NO_DAMAGE = 'noDamage'
UNKNOWN = 'unknown'

NO_PIERCING = 1000.0
JET_START_ARMOR_SCALE = 0.001

Reading = namedtuple('Reading', ('chance', 'armor', 'outcome', 'is_he'))
Readings = namedtuple('Readings', ('loaded', 'spare_he'))
NOTHING = Readings(None, None)


class Rules(object):
    """The game's own per-layer formulas, passed in so the walk below stays the game's."""

    def __init__(self, penetration_armor, should_ricochet, has_penetration_loss, is_destructible,
                 shield_factor=3.0, absorption_factor=0.0):
        self.penetration_armor = penetration_armor
        self.should_ricochet = should_ricochet
        self.has_penetration_loss = has_penetration_loss
        self.is_destructible = is_destructible
        self.shield_factor = shield_factor
        self.absorption_factor = absorption_factor


def chance(percent, min_pp, max_pp):
    if percent <= min_pp:
        return 1.0
    if percent >= max_pp:
        return 0.0
    return (max_pp - percent) / (max_pp - min_pp)


def _needed(full_pp, percent):
    return full_pp * percent / 100.0


def analyse(shell, collisions, full_pp, min_pp, max_pp, rules, modern_he=False):
    if modern_he:
        return _modern_he(shell, collisions, full_pp, min_pp, max_pp, rules)
    return _default(shell, collisions, full_pp, min_pp, max_pp, rules)


def _default(shell, collisions, full_pp, min_pp, max_pp, rules):
    piercing_power = full_pp
    loses_power = rules.has_penetration_loss(shell.kind)
    is_jet = False
    jet_start = 0.0
    absorbed = 0.0
    ignored = set()
    undefined = False
    for hit in collisions:
        if not rules.is_destructible(hit.compName):
            break
        if is_jet:
            gap = hit.dist - jet_start
            if gap > 0.0 and loses_power:
                piercing_power *= 1.0 - gap * shell.type.piercingPowerLossFactorByDistance
        mat = hit.matInfo
        if mat is None:
            undefined = False
        else:
            key = (hit.compName, mat.kind)
            if key in ignored:
                continue
            if mat.armor is None:
                undefined = True
                continue
            cos = hit.hitAngleCos if mat.useHitAngle else 1.0
            if not is_jet and rules.should_ricochet(shell, cos, mat):
                return _unless_undefined(undefined, Reading(0.0, None, RICOCHET, False))
            percent = NO_PIERCING
            if piercing_power > 0.0:
                armor = rules.penetration_armor(shell, cos, mat)
                percent = 100.0 + (armor - piercing_power) / full_pp * 100.0
                piercing_power -= armor
                absorbed += armor
            if mat.vehicleDamageFactor:
                if percent == NO_PIERCING:
                    return _unless_undefined(undefined, Reading(0.0, absorbed or None, NO_DAMAGE, False))
                reading = Reading(chance(percent, min_pp, max_pp), _needed(full_pp, percent), PEN, False)
                return reading if reading.chance > 0.0 else _unless_undefined(undefined, reading)
            if mat.extra and percent <= max_pp:
                undefined = False
            if mat.collideOnceOnly:
                ignored.add(key)
        if piercing_power <= 0.0:
            break
        if loses_power:
            is_jet = True
            jet_start = hit.dist + (mat.armor if mat is not None else 0.0) * JET_START_ARMOR_SCALE
    return _unless_undefined(undefined, Reading(0.0, absorbed or None, NO_DAMAGE, False))


def _unless_undefined(undefined, reading):
    return Reading(None, None, UNKNOWN, False) if undefined else reading


def _modern_he(shell, collisions, full_pp, min_pp, max_pp, rules):
    piercing_power = full_pp
    absorption = 0.0
    absorbed = 0.0
    ignored = set()
    for hit in collisions:
        if not rules.is_destructible(hit.compName):
            break
        mat = hit.matInfo
        if mat is None or (hit.compName, mat.kind) in ignored:
            continue
        cos = hit.hitAngleCos if mat.useHitAngle else 1.0
        percent = NO_PIERCING
        armor = 0.0
        if full_pp > 0.0:
            armor = rules.penetration_armor(shell, cos, mat)
            percent = 100.0 + (armor - piercing_power) / full_pp * 100.0
        if mat.vehicleDamageFactor:
            if percent == NO_PIERCING:
                return Reading(0.0, None, NO_DAMAGE, True)
            sure = percent <= min_pp and absorption == 0
            return Reading(1.0 if sure else chance(percent, min_pp, max_pp), _needed(full_pp, percent), PEN, True)
        if shell.type.shieldPenetration:
            piercing_power -= armor * rules.shield_factor
            absorbed += armor * rules.shield_factor
            absorption += armor * rules.absorption_factor
        if percent > max_pp or not shell.type.shieldPenetration or absorption >= shell.type.maxDamage:
            return Reading(0.0, absorbed or None, NO_DAMAGE, True)
        if mat.collideOnceOnly:
            ignored.add((hit.compName, mat.kind))
    return Reading(0.0, absorbed or None, NO_DAMAGE, True)


class Smoother(object):
    HOLD_SECONDS = 0.3
    ARMOR_DEAD_BAND = 5.0
    CHANCE_DEAD_BAND = 0.03

    def __init__(self):
        self.reset()

    def reset(self):
        self._shown = None
        self._last_seen = None
        self._candidate = None
        self._candidate_since = None

    def update(self, reading, now):
        if reading is None:
            if self._shown is not None and now - self._last_seen <= self.HOLD_SECONDS:
                return self._shown
            self.reset()
            return None
        self._last_seen = now
        if self._shown is None or self._kind(reading) != self._kind(self._shown) or self._is_worse(reading):
            return self._show(reading, now)
        if self._within_dead_band(reading):
            self._candidate = None
            return self._shown
        if self._candidate is None or self._kind(reading) != self._kind(self._candidate):
            self._candidate, self._candidate_since = reading, now
        else:
            self._candidate = reading
        if now - self._candidate_since >= self.HOLD_SECONDS:
            return self._show(reading, now)
        return self._shown

    def _show(self, reading, now):
        self._shown = reading
        self._candidate = None
        return reading

    @staticmethod
    def _kind(reading):
        return reading.outcome, reading.is_he

    def _is_worse(self, reading):
        return (reading.chance or 0.0) < (self._shown.chance or 0.0) - self.CHANCE_DEAD_BAND

    def _within_dead_band(self, reading):
        if reading.armor is None or self._shown.armor is None:
            return reading.armor == self._shown.armor and reading.chance == self._shown.chance
        return (abs(reading.armor - self._shown.armor) <= self.ARMOR_DEAD_BAND
                and abs((reading.chance or 0.0) - (self._shown.chance or 0.0)) <= self.CHANCE_DEAD_BAND)


def shown_gun_marker(states_by_type):
    if not states_by_type:
        return None
    from AvatarInputHandler import aih_global_binding
    from aih_constants import GUN_MARKER_FLAG, GUN_MARKER_TYPE

    flags = aih_global_binding.bindRO(aih_global_binding.BINDING_ID.GUN_MARKERS_FLAGS).__get__(None, None).value
    client_shown = flags & GUN_MARKER_FLAG.CLIENT_MODE_ENABLED or not flags & GUN_MARKER_FLAG.SERVER_MODE_ENABLED
    return states_by_type.get(GUN_MARKER_TYPE.CLIENT if client_shown else GUN_MARKER_TYPE.SERVER)


RETICLE_COLORS = {1: 'white', 2: 'red', 3: 'orange', 4: 'green'}


def game_reticle(gun_marker_state, player_team, piercing_multiplier):
    from AvatarInputHandler import gun_marker_ctrl

    result = gun_marker_ctrl._CrosshairShotResults.getShotResult(gun_marker_state, player_team, piercing_multiplier)
    return RETICLE_COLORS.get(result, str(result))


def read(gun_marker_state, player_team, piercing_multiplier, shells_left=None):
    """Mirrors _CrosshairShotResults.getShotResult's setup; NOTHING where the reticle stays white."""
    import BigWorld
    import constants
    from AvatarInputHandler import gun_marker_ctrl
    from DestructibleEntity import DestructibleEntity
    from Vehicle import Vehicle

    collision = gun_marker_state.collData
    if collision is None:
        return NOTHING
    entity = collision.entity
    if not isinstance(entity, (Vehicle, DestructibleEntity)):
        return NOTHING
    if entity.health <= 0 or entity.publicInfo['team'] == player_team:
        return NOTHING
    player = BigWorld.player()
    if player is None:
        return NOTHING
    descriptor = player.getVehicleDescriptor()
    slot = descriptor.gunInstallations[gun_marker_state.gunInstallationIndex]
    shot = descriptor.shot if slot.isMainInstallation() else slot.gun.shots[0]
    distance = (gun_marker_state.position - player.getOwnVehiclePosition()).length
    results = gun_marker_ctrl._CrosshairShotResults
    collisions = results._getAllCollisionDetails(gun_marker_state.position, gun_marker_state.direction, entity)
    if collisions is None:
        return NOTHING
    rules = _game_rules(results, entity, DestructibleEntity)
    he_kind = constants.SHELL_TYPES.HIGH_EXPLOSIVE

    def analyse_shot(a_shot):
        shell = a_shot.shell
        full_pp = gun_marker_ctrl.computePiercingPowerAtDist(a_shot.piercingPower, distance, a_shot.maxDistance,
                                                             piercing_multiplier)
        min_pp, max_pp = results._computePiercingPowerRandomization(shell)
        is_he = shell.kind == he_kind
        modern_he = is_he and shell.type.mechanics == constants.SHELL_MECHANICS_TYPE.MODERN
        return analyse(shell, collisions, full_pp, min_pp, max_pp, rules, modern_he)._replace(is_he=is_he)

    spare = []
    if slot.isMainInstallation() and shot.shell.kind != he_kind:
        spare = [analyse_shot(a_shot) for a_shot in _carried(descriptor.gun.shots, he_kind, shells_left or {})]
    return Readings(analyse_shot(shot), best_chance(spare))


def _carried(shots, kind, shells_left):
    return [shot for shot in shots if shot.shell.kind == kind and shells_left.get(shot.shell.compactDescr, 0) > 0]


def best_chance(readings):
    if not readings:
        return None
    return max(readings, key=lambda reading: reading.chance or 0.0)


def _game_rules(results, entity, destructible_type):
    from items.components import component_constants

    if isinstance(entity, destructible_type):
        is_destructible = entity.isDestructibleComponent
    else:
        is_destructible = lambda _: True
    return Rules(results._computePenetrationArmor, results._shouldRicochet,
                 lambda kind: results._SHELL_EXTRA_DATA[kind].hasPenetrationLoss, is_destructible,
                 component_constants.MODERN_HE_PIERCING_POWER_REDUCTION_FACTOR_FOR_SHIELDS,
                 component_constants.MODERN_HE_DAMAGE_ABSORPTION_FACTOR)
