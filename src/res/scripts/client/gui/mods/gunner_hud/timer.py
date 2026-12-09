from __future__ import division

import BigWorld
from PlayerEvents import g_playerEvents
from debug_utils import LOG_CURRENT_EXCEPTION, LOG_NOTE
from helpers import dependency
from skeletons.gui.battle_session import IBattleSessionProvider

from . import aim, config, gun_cooling, penetration, schedule, stance_charge
from .aim_view import AimBarView
from .penetration_view import PenetrationView, penetration_text
from .view import CHARGE_ALIASES, PanelView, format_cooling, format_magazine, format_segments

TICK_SECONDS = 0.1
_GUN = 'gun'
_CREW_ROLES = ('commander', 'gunner', 'driver', 'radioman', 'loader')


def penalised(device_states, stun_end, server_time):
    # See README, "Damaged gun, injured crew, stun".
    for name in device_states:
        if name == _GUN or name.startswith(_CREW_ROLES):
            return True
    return stun_end > 0 and stun_end > server_time()


class GunnerHud(object):
    _sessionProvider = dependency.descriptor(IBattleSessionProvider)

    def __init__(self):
        self._settings = config.load()
        self._view = None
        self._aim_view = None
        self._charge_views = {}
        self._charge_countdowns = dict((stance, stance_charge.ChargeCountdown()) for stance in CHARGE_ALIASES)
        self._charge_log = None
        self._pen_view = None
        self._pen_smoother = penetration.Smoother()
        self._spare_he_smoother = penetration.Smoother()
        self._pen_log = None
        self._shells_log = None
        self._gun_marker_states = {}
        self._cooldown = aim.CooldownTracker()
        self._aim_smoother = aim.AimSmoother()
        self._penalty = aim.PenaltyTracker()
        self._last_accurate_mode = None
        self._last_penalty = None
        self._shell_counts = {}
        self._watched_ammo = None
        self._callback_id = None
        self._crosshair = None
        self._factor = 1.0

    def start(self):
        if not self._settings['enabled'] or self._view is not None:
            return
        self._view = PanelView(self._settings, self._on_moved)
        self._sync_aim_view()
        self._sync_charge_views()
        self._sync_pen_view()
        g_playerEvents.onAvatarReady += self._on_avatar_ready
        g_playerEvents.onAvatarBecomeNonPlayer += self._on_avatar_left

    def apply_settings(self):
        if not self._settings['enabled']:
            self.stop()
            return
        self.start()
        self._sync_aim_view()
        self._sync_charge_views()
        self._sync_pen_view()

    def _sync_aim_view(self):
        wanted = self._settings['aimTimer']['enabled']
        if wanted and self._aim_view is None:
            self._aim_view = AimBarView(self._settings, self._on_moved)
            self._aim_smoother.reset()
            if self._crosshair is not None:
                self._on_crosshair_changed()
        elif not wanted and self._aim_view is not None:
            self._aim_view.destroy()
            self._aim_view = None

    def _sync_charge_views(self):
        charge_settings = self._settings['abilityCharge']
        if charge_settings['enabled'] and not self._charge_views:
            for stance, alias in CHARGE_ALIASES.items():
                self._charge_views[stance] = PanelView(self._settings, self._on_moved, alias, charge_settings[stance])
                self._charge_countdowns[stance].reset()
            if self._crosshair is not None:
                self._on_crosshair_changed()
        elif not charge_settings['enabled'] and self._charge_views:
            self._destroy_charge_views()

    def _sync_pen_view(self):
        wanted = self._settings['penetration']['enabled']
        if wanted and self._pen_view is None:
            self._pen_view = PenetrationView(self._settings, self._on_moved)
            self._reset_pen_smoothers()
            if self._crosshair is not None:
                self._on_crosshair_changed()
        elif not wanted and self._pen_view is not None:
            self._pen_view.destroy()
            self._pen_view = None

    def _destroy_charge_views(self):
        for view in self._charge_views.values():
            view.destroy()
        self._charge_views = {}

    def stop(self):
        if self._view is None:
            return
        g_playerEvents.onAvatarReady -= self._on_avatar_ready
        g_playerEvents.onAvatarBecomeNonPlayer -= self._on_avatar_left
        self._cancel_tick()
        self._unfollow_crosshair()
        self._unwatch_shots()
        self._view.destroy()
        self._view = None
        if self._aim_view is not None:
            self._aim_view.destroy()
            self._aim_view = None
        self._destroy_charge_views()
        if self._pen_view is not None:
            self._pen_view.destroy()
            self._pen_view = None

    @property
    def settings(self):
        return self._settings

    def _on_moved(self):
        config.save(self._settings)

    def _on_avatar_ready(self):
        self._factor = 1.0
        self._cooldown.reset()
        self._aim_smoother.reset()
        self._penalty.reset()
        for countdown in self._charge_countdowns.values():
            countdown.reset()
        self._charge_log = None
        self._reset_pen_smoothers()
        self._gun_marker_states = {}
        self._last_accurate_mode = None
        self._last_penalty = None
        self._cancel_tick()
        self._follow_crosshair()
        self._watch_shots()
        self._tick()

    def _on_avatar_left(self):
        self._cancel_tick()
        self._unfollow_crosshair()
        self._unwatch_shots()
        if self._view is not None:
            self._view.hide()
        if self._aim_view is not None:
            self._aim_view.hide()
        for view in self._charge_views.values():
            view.hide()
        if self._pen_view is not None:
            self._pen_view.hide()

    def _cancel_tick(self):
        if self._callback_id is not None:
            BigWorld.cancelCallback(self._callback_id)
            self._callback_id = None

    def _tick(self):
        self._callback_id = BigWorld.callback(TICK_SECONDS, self._tick)
        try:
            self._view.show(self._segments())
        except Exception:
            LOG_CURRENT_EXCEPTION()
            self._view.hide()
        if self._aim_view is not None:
            try:
                self._aim_view.show(self._aim_display())
            except Exception:
                LOG_CURRENT_EXCEPTION()
                self._aim_smoother.reset()
                self._aim_view.hide()
        if self._charge_views:
            try:
                self._show_charges()
            except Exception:
                LOG_CURRENT_EXCEPTION()
                for stance, view in self._charge_views.items():
                    self._charge_countdowns[stance].reset()
                    view.hide()
        if self._pen_view is not None:
            try:
                self._show_penetration()
            except Exception:
                LOG_CURRENT_EXCEPTION()
                self._reset_pen_smoothers()
                self._pen_view.hide()

    def _watch_shots(self):
        self._unwatch_shots()
        ammo = self._sessionProvider.shared.ammo
        if ammo is None:
            return
        self._watched_ammo = ammo
        self._shell_counts = {}
        ammo.onShellsUpdated += self._on_shells_updated

    def _unwatch_shots(self):
        if self._watched_ammo is not None:
            self._watched_ammo.onShellsUpdated -= self._on_shells_updated
            self._watched_ammo = None

    def _on_shells_updated(self, shell_cd, quantity, *_):
        previous = self._shell_counts.get(shell_cd)
        self._shell_counts[shell_cd] = quantity
        if previous is not None and quantity < previous:
            self._cooldown.shot(BigWorld.time())

    def _crosshair_events(self, crosshair):
        return (crosshair.onCrosshairPositionChanged, crosshair.onCrosshairSizeChanged,
                crosshair.onCrosshairScaleChanged, crosshair.onCrosshairViewChanged)

    def _follow_crosshair(self):
        self._unfollow_crosshair()
        crosshair = self._sessionProvider.shared.crosshair
        if crosshair is None:
            return
        self._crosshair = crosshair
        for event in self._crosshair_events(crosshair):
            event += self._on_crosshair_changed
        crosshair.onGunMarkerStateChanged += self._on_gun_marker_state
        self._on_crosshair_changed()

    def _unfollow_crosshair(self):
        if self._crosshair is None:
            return
        for event in self._crosshair_events(self._crosshair):
            event -= self._on_crosshair_changed
        self._crosshair.onGunMarkerStateChanged -= self._on_gun_marker_state
        self._crosshair = None
        self._gun_marker_states = {}

    def _on_gun_marker_state(self, marker_type, gun_marker_state, *_):
        self._gun_marker_states[marker_type] = gun_marker_state

    def _on_crosshair_changed(self, *_):
        try:
            x, y = self._crosshair_offset(self._crosshair)
            view_id = self._crosshair.getViewID()
            self._view.set_anchor(x, y, view_id)
            if self._aim_view is not None:
                self._aim_view.set_anchor(x, y, view_id)
            for view in self._charge_views.values():
                view.set_anchor(x, y, view_id)
            if self._pen_view is not None:
                self._pen_view.set_anchor(x, y, view_id)
        except Exception:
            LOG_CURRENT_EXCEPTION()

    def _crosshair_offset(self, crosshair):
        scale = max(crosshair.getScaleFactor(), 1.0)
        width, height = crosshair.getSize()
        x, y = crosshair.getDisaredPosition()
        return (int(x - width / scale / 2), int(y - height / scale / 2))

    def _segments(self):
        slots = self.slots()
        if slots is None:
            return self._no_autoreload_segments()
        if not self._settings['autoreloaderLine']:
            return None
        if self._settings['hideWhenFull'] and all(slot.state == schedule.LOADED for slot in slots):
            return None
        return format_segments(slots, self._settings, schedule.shell_damage(self._sessionProvider.shared.ammo))

    def _no_autoreload_segments(self):
        ammo = self._sessionProvider.shared.ammo
        if ammo is not None and ammo.getGunSettings().isRegularClip:
            return self._magazine_segments(ammo)
        return self._cooling_segments()

    def _magazine_segments(self, ammo):
        if not self._settings['magazineLine'] or ammo.getCurrentShellCD() is None:
            return None
        shells_total, shells_in_clip = ammo.getCurrentShells()
        if shells_in_clip < 0 or max(shells_total, shells_in_clip) <= 0:
            return None
        clip_size = ammo.getGunSettings().clip.size
        if self._settings['hideWhenFull'] and shells_in_clip == clip_size:
            return None
        return format_magazine(shells_in_clip, clip_size, schedule.shell_damage(ammo), self._settings)

    def _cooling_segments(self):
        if not self._settings['aresLine']:
            return None
        status = gun_cooling.read_status(self._sessionProvider.shared.ammo)
        if status is None or (self._settings['hideWhenFull'] and status.state == gun_cooling.COLD):
            return None
        return format_cooling(status, self._settings)

    def _show_charges(self):
        charges = stance_charge.read_charges()
        now = BigWorld.time()
        self._log_charge(next((charge for charge in charges.values() if charge and charge.active), None), now)
        colors = self._settings['colors']
        for stance, view in self._charge_views.items():
            charge = charges.get(stance)
            seconds = self._charge_countdowns[stance].update(charge, now)
            if seconds is None:
                view.hide()
                continue
            color = colors['loading'] if charge.active else colors['shellTime']
            view.show([(stance_charge.format_seconds(seconds), color)])

    def _reset_pen_smoothers(self):
        self._pen_smoother.reset()
        self._spare_he_smoother.reset()

    def _show_penetration(self):
        player = BigWorld.player()
        if player is None or not player.isVehicleAlive:
            self._reset_pen_smoothers()
            self._pen_view.hide()
            return
        readings = penetration.NOTHING
        gun_marker_state = penetration.shown_gun_marker(self._gun_marker_states)
        if gun_marker_state is not None:
            readings = penetration.read(gun_marker_state, self._player_team(), self._piercing_multiplier(),
                                        self._spare_shells_left())
        now = BigWorld.time()
        shown = self._pen_smoother.update(readings.loaded, now)
        spare_he = self._spare_he_smoother.update(readings.spare_he, now)
        if shown is None or (readings.loaded is not None and readings.spare_he is None):
            spare_he = None
            self._spare_he_smoother.reset()
        self._pen_view.show(shown, spare_he)
        self._log_penetration(shown, spare_he, readings, gun_marker_state)

    def _spare_shells_left(self):
        ammo = self._sessionProvider.shared.ammo
        if ammo is None or not self._settings['penetration']['spareHe']:
            return {}
        shells_left = dict((shell_cd, counts[0]) for shell_cd, counts in ammo.getShellsLayout())
        self._log_shells(shells_left)
        return shells_left

    def _log_shells(self, shells_left):
        descriptor = BigWorld.player().getVehicleDescriptor()
        shots = [(shot.shell.kind, shot.shell.compactDescr) for shot in descriptor.gun.shots]
        entry = (descriptor.shot.shell.compactDescr, tuple(shots), tuple(sorted(shells_left.items())))
        if entry == self._shells_log:
            return
        self._shells_log = entry
        LOG_NOTE('[gunner_hud] shells: loaded %s, gun shots %s, ammo %s' % entry)

    def _log_penetration(self, shown, spare_he, readings, gun_marker_state):
        text = None if shown is None else penetration_text(shown, spare_he)
        if text == self._pen_log or text is None:
            self._pen_log = text
            return
        self._pen_log = text
        reticle = 'none' if gun_marker_state is None else penetration.game_reticle(
            gun_marker_state, self._player_team(), self._piercing_multiplier())
        now = 'none' if readings.loaded is None else penetration_text(readings.loaded, readings.spare_he)
        spare = 'none' if readings.spare_he is None else penetration_text(readings.spare_he)
        LOG_NOTE('[gunner_hud] penetration shown %s, now %s, game reticle %s, spare HE %s' % (text, now, reticle, spare))

    def _player_team(self):
        return self._sessionProvider.getArenaDP().getNumberOfTeam()

    def _piercing_multiplier(self):
        feedback = self._sessionProvider.shared.feedback
        attrs = feedback.getVehicleAttrs() if feedback is not None else None
        return (attrs or {}).get('gunPiercing', 1)

    def _log_charge(self, charge, now):
        if charge is None or charge.energy >= charge.cost:
            self._charge_log = None
            return
        last = self._charge_log
        if last is not None and charge.energy < last[1]:
            last = None
        key = (charge.stance, charge.flags)
        if last is not None and last[0] == key:
            return
        measured = None
        if last is not None and last[0][0] == charge.stance and now > last[2]:
            measured = (charge.energy - last[1]) / (now - last[2])
        LOG_NOTE('[gunner_hud] %s stance, flags %d, energy %.1f/%.0f, predicted %.2f/s, measured since last %s'
                 % (charge.stance, charge.flags, charge.energy, charge.cost, charge.rate,
                    'n/a' if measured is None else '%.2f/s' % measured))
        self._charge_log = (key, charge.energy, now)

    def _aim_display(self):
        status = self._aim_status()
        if status is None:
            self._aim_smoother.reset()
            return None
        return self._aim_smoother.update(status, BigWorld.time())

    def _aim_status(self):
        player = BigWorld.player()
        rotator = getattr(player, 'gunRotator', None)
        if rotator is None or not player.isVehicleAlive:
            return None
        # Private game state, as in XVM's aim timer. The game's own "ideal" circle includes the movement
        # penalty, so the best circle is rebuilt from the gun's dispersion and the stationary multiplier.
        current, ideal, _, hot_ideal = rotator._VehicleGunRotator__dispersionAngles
        if min(current, ideal, hot_ideal) <= 0:
            return None
        stationary_multiplier, aiming_time = player._PlayerAvatar__dispersionInfo[0], player._PlayerAvatar__dispersionInfo[5]
        gun = player._PlayerAvatar__getDetailedVehicleDescriptor().gun
        best = gun.shotDispersionAngle * stationary_multiplier
        penalty = self._aim_penalty(player, stationary_multiplier)
        if 'dualAccuracy' not in gun.tags:
            return aim.aim_status(current, best, aiming_time, penalty=penalty)
        # On dual accuracy guns the base dispersion is the cooled one; the after-shot value is the hot one.
        factor = gun.shotDispersionAngle / gun.dualAccuracy.afterShotDispersionAngle
        return aim.aim_status(current, best / factor, aiming_time, self._dual_accuracy(gun, ideal, hot_ideal, factor),
                              penalty)

    def _aim_penalty(self, player, multiplier):
        device_states = getattr(player, 'deviceStates', None) or {}
        stun_end = getattr(getattr(player, 'vehicle', None), 'stunInfo', 0.0) or 0.0
        is_penalised = penalised(device_states, stun_end, lambda: BigWorld.serverTime())
        penalty = self._penalty.update(multiplier, is_penalised, BigWorld.time())
        shown = round(penalty, 2)
        if shown != self._last_penalty:
            self._last_penalty = shown
            LOG_NOTE('[gunner_hud] aim penalty %.2f (multiplier %.4f, devices %s, stunned %s)'
                     % (penalty, multiplier, sorted(device_states.items()), stun_end > 0))
        return penalty if self._settings['aimTimer']['penalty'] else 1.0

    def _dual_accuracy(self, gun, ideal, hot_ideal, factor):
        active = aim.accurate_mode_active(ideal, hot_ideal, factor)
        if active != self._last_accurate_mode:
            self._last_accurate_mode = active
            LOG_NOTE('[gunner_hud] accurate mode %s (ideal %.4f, hot ideal %.4f, factor %.3f, base delay %.2f)'
                     % ('on' if active else 'off', ideal, hot_ideal, factor, gun.dualAccuracy.coolingDelay))
        cooldown = self._cooldown.update(active, BigWorld.time(), gun.dualAccuracy.coolingDelay)
        return aim.DualAccuracy(active, factor, cooldown)

    def slots(self):
        ammo = self._sessionProvider.shared.ammo
        if ammo is None:
            return None
        gun = ammo.getGunSettings()
        if not gun.hasAutoReload() or ammo.getCurrentShellCD() is None:
            return None
        shells_total, shells_in_clip = ammo.getCurrentShells()
        if shells_total < 0 or shells_in_clip < 0:
            return None
        clip_size = gun.clip.size
        reload_times = gun.autoReload.reloadTime
        current_left = self._current_shell_time_left(ammo, reload_times, clip_size, shells_in_clip)
        return schedule.build_schedule(clip_size, shells_in_clip, shells_total, reload_times, self._factor, current_left)

    def _current_shell_time_left(self, ammo, reload_times, clip_size, shells_in_clip):
        clip_state = ammo.getPartiallyReloadingClipState()
        if clip_state.isReloading() and clip_state.getBaseValue() > 0:
            self._factor = schedule.reload_factor(reload_times, clip_size, 0.0, clip_state.getBaseValue(), shells_in_clip)
            return clip_state.getTimeLeft()
        gun = ammo.getGunSettings()
        if ammo.getShellChangeTime() > 0 and gun.hasShellChangeFactor():
            empty_magazine_time = ammo.getShellChangeTime() / gun.getShellChangeFactor()
            self._factor = schedule.factor_from_empty_magazine_time(reload_times, empty_magazine_time)
        gun_state = ammo.getGunReloadingState()
        if shells_in_clip == 0 and gun_state.isReloading():
            return gun_state.getTimeLeft()
        return schedule.shell_load_time(reload_times, clip_size, shells_in_clip, self._factor)
