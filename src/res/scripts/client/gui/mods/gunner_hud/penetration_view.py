from __future__ import division

from gui.battle_control.battle_constants import CROSSHAIR_VIEW_ID
from gui.mods.gambiter import g_guiFlash
from gui.mods.gambiter.flash import COMPONENT_ALIGN, COMPONENT_EVENT, COMPONENT_TYPE

from . import penetration
from .view import dragged_offset, view_offset

_PREFIX = 'maksforgeGunnerHudPen'
CHANCE = _PREFIX + 'Chance'
ARMOR = _PREFIX + 'Armor'
_LABEL_OFFSETS = {CHANCE: (-30, 0), ARMOR: (36, 0)}

ALPHA = 0.9
FADED_ALPHA = 0.35
FADE_AFTER_SECONDS = 0.3

_SHADOW = {'color': 0x000000, 'alpha': 0.8, 'blurX': 2, 'blurY': 2, 'strength': 2, 'quality': 2}


def rounded_chance(chance):
    if chance <= 0.0:
        return 0
    if chance >= 1.0:
        return 100
    return min(95, max(5, int(round(chance * 20)) * 5))


def rounded_armor(armor):
    if armor < 100:
        return int(round(armor))
    return int(round(armor / 5.0)) * 5


def chance_segments(reading, colors):
    if reading.outcome == penetration.UNKNOWN:
        return [('?', colors['shellTime'])]
    shown = rounded_chance(reading.chance)
    if shown == 100:
        return [('100%', colors['loaded'])]
    if shown > 0:
        return [('%d%%' % shown, colors['loading'])]
    if reading.is_he and reading.outcome == penetration.PEN:
        return [('0% HE', colors['shellTime'])]
    return [('0%', colors['penalty'])]


def armor_segments(reading, colors):
    if reading.outcome == penetration.RICOCHET:
        return [('ricochet', colors['shellTime'])]
    if reading.outcome == penetration.NO_DAMAGE and reading.armor is None:
        return [('no damage', colors['shellTime'])]
    if reading.outcome == penetration.NO_DAMAGE:
        return [('%d' % rounded_armor(reading.armor), colors['count']), (' mm, no damage', colors['shellTime'])]
    if reading.armor is None:
        return [('? mm', colors['shellTime'])]
    return [('%d' % rounded_armor(reading.armor), colors['count']), (' mm', colors['shellTime'])]


def penetration_text(reading):
    colors = dict((name, name) for name in ('loaded', 'loading', 'penalty', 'shellTime', 'count'))
    chance = ''.join(part for part, _ in chance_segments(reading, colors))
    return '%s %s' % (chance, ''.join(part for part, _ in armor_segments(reading, colors)))


class PenetrationView(object):

    def __init__(self, settings, on_moved):
        self._settings = settings
        self._on_moved = on_moved
        self._anchor = (0, 0)
        self._view_id = None
        self._shown = {}
        self._reading = None
        self._alpha = ALPHA
        for alias in (CHANCE, ARMOR):
            props = {'text': '', 'isHtml': True, 'visible': False, 'alignX': COMPONENT_ALIGN.CENTER,
                     'alignY': COMPONENT_ALIGN.CENTER, 'glowfilter': _SHADOW, 'drag': True}
            g_guiFlash.createComponent(alias, COMPONENT_TYPE.LABEL, props)
            self._shown[alias] = dict(props)
        COMPONENT_EVENT.UPDATED += self._on_component_updated

    def destroy(self):
        COMPONENT_EVENT.UPDATED -= self._on_component_updated
        for alias in self._shown:
            g_guiFlash.deleteComponent(alias)
        self._shown = {}

    def set_anchor(self, x, y, view_id=None):
        if ((x, y), view_id) == (self._anchor, self._view_id):
            return
        self._anchor = (x, y)
        self._view_id = view_id
        self.show(self._reading, self._alpha)

    def hide(self):
        self.show(None)

    def show(self, reading, alpha=ALPHA):
        self._reading = reading
        self._alpha = alpha
        if reading is None or self._view_id == CROSSHAIR_VIEW_ID.STRATEGIC:
            for alias in self._shown:
                self._update(alias, {'visible': False})
            return
        colors = self._settings['colors']
        self._show_label(CHANCE, chance_segments(reading, colors), alpha)
        self._show_label(ARMOR, armor_segments(reading, colors), alpha)

    def _show_label(self, alias, segments, alpha):
        text = ''.join("<font color='#%s'>%s</font>" % (color, part) for part, color in segments)
        html = "<font face='$FieldFont' size='%d'>%s</font>" % (self._settings['fontSize'], text)
        x, y = self._position(alias)
        self._update(alias, {'visible': True, 'text': html, 'alpha': alpha, 'x': x, 'y': y})

    def _position(self, alias):
        offset = view_offset(self._settings['penetration'], self._view_id)
        dx, dy = _LABEL_OFFSETS[alias]
        return (self._anchor[0] + offset['x'] + dx, self._anchor[1] + offset['y'] + dy)

    def _update(self, alias, props):
        shown = self._shown[alias]
        changed = dict((key, value) for key, value in props.items() if shown.get(key) != value)
        if changed:
            shown.update(changed)
            g_guiFlash.updateComponent(alias, changed)

    def _on_component_updated(self, alias, props):
        if alias not in _LABEL_OFFSETS or 'x' not in props or 'y' not in props:
            return
        dx, dy = _LABEL_OFFSETS[alias]
        self._shown[alias].update(x=props['x'], y=props['y'])
        offset = dragged_offset(self._settings['penetration'], self._view_id)
        offset['x'] = int(props['x']) - dx - self._anchor[0]
        offset['y'] = int(props['y']) - dy - self._anchor[1]
        self._on_moved()
        self.show(self._reading, self._alpha)
