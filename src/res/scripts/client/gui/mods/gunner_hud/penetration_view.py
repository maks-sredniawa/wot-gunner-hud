from __future__ import division

from gui.battle_control.battle_constants import CROSSHAIR_VIEW_ID
from gui.mods.gambiter import g_guiFlash
from gui.mods.gambiter.flash import COMPONENT_ALIGN, COMPONENT_EVENT, COMPONENT_TYPE

from . import penetration
from .view import dragged_offset, view_offset

_PREFIX = 'maksforgeGunnerHudPen'
TOP = _PREFIX + '1Top'
BOTTOM = _PREFIX + '2Bottom'
SPARE_HE = _PREFIX + '3SpareHe'

BIG_SIZE_STEP = 6
SMALL_SIZE_STEP = 1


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


def verdict_color(shown_chance, colors):
    if shown_chance == 100:
        return colors['loaded']
    if shown_chance > 0:
        return colors['loading']
    return colors['penalty']


def lines(reading, colors):
    if reading.outcome == penetration.RICOCHET:
        return ('ricochet', colors['penalty'], False), None
    if reading.outcome == penetration.UNKNOWN:
        return ('?', colors['shellTime'], True), None
    if reading.outcome == penetration.NO_DAMAGE:
        verdict = ('no pen' if reading.is_he else 'no damage', colors['penalty'], False)
        if reading.armor is None:
            return verdict, None
        return ('%d' % rounded_armor(reading.armor), colors['penalty'], True), verdict
    shown = rounded_chance(reading.chance)
    armor = '?' if reading.armor is None else '%d' % rounded_armor(reading.armor)
    if reading.is_he and shown == 0:
        return (armor, colors['count'], True), ('HE pen est. 0%', colors['shellTime'], False)
    color = verdict_color(shown, colors)
    return (armor, color, True), ('pen est. %d%%' % shown, color, False)


def spare_he_line(reading, colors):
    if reading is None or reading.outcome != penetration.PEN:
        return None
    shown = rounded_chance(reading.chance)
    if shown == 0:
        return None
    return 'HE pen est. %d%%' % shown, colors['count'], False


def penetration_text(reading, spare_he=None):
    colors = dict((name, name) for name in ('loaded', 'loading', 'penalty', 'shellTime', 'count'))
    shown = lines(reading, colors) + (spare_he_line(spare_he, colors),)
    return ' / '.join(line[0] for line in shown if line is not None)


class PenetrationView(object):

    def __init__(self, settings, on_moved):
        self._settings = settings
        self._on_moved = on_moved
        self._anchor = (0, 0)
        self._view_id = None
        self._shown = {}
        self._reading = None
        self._spare_he = None
        self._bottom_shown = False
        for alias in (TOP, BOTTOM, SPARE_HE):
            props = {'text': '', 'isHtml': True, 'visible': False, 'alignX': COMPONENT_ALIGN.CENTER,
                     'alignY': COMPONENT_ALIGN.CENTER, 'drag': True}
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
        self.show(self._reading, self._spare_he)

    def hide(self):
        self.show(None)

    def show(self, reading, spare_he=None):
        self._reading = reading
        self._spare_he = spare_he
        if reading is None or self._view_id == CROSSHAIR_VIEW_ID.STRATEGIC:
            for alias in self._shown:
                self._update(alias, {'visible': False})
            return
        colors = self._settings['colors']
        top, bottom = lines(reading, colors)
        self._bottom_shown = bottom is not None
        self._show_label(TOP, top)
        self._show_label(BOTTOM, bottom)
        self._show_label(SPARE_HE, spare_he_line(spare_he, colors))

    def _show_label(self, alias, line):
        if line is None:
            self._update(alias, {'visible': False})
            return
        text, color, is_big = line
        size = self._settings['fontSize'] + (BIG_SIZE_STEP if is_big else SMALL_SIZE_STEP)
        html = "<font face='$FieldFont' size='%d' color='#%s'><b>%s</b></font>" % (size, color, text)
        x, y = self._position(alias)
        self._update(alias, {'visible': True, 'text': html, 'x': x, 'y': y})

    def _label_offset(self, alias):
        if alias == TOP:
            return 0, 0
        under_top = self._settings['fontSize'] + BIG_SIZE_STEP
        if alias == SPARE_HE and self._bottom_shown:
            return 0, under_top + self._settings['fontSize'] + SMALL_SIZE_STEP
        return 0, under_top

    def _position(self, alias):
        offset = view_offset(self._settings['penetration'], self._view_id)
        dx, dy = self._label_offset(alias)
        return (self._anchor[0] + offset['x'] + dx, self._anchor[1] + offset['y'] + dy)

    def _update(self, alias, props):
        shown = self._shown[alias]
        changed = dict((key, value) for key, value in props.items() if shown.get(key) != value)
        if changed:
            shown.update(changed)
            g_guiFlash.updateComponent(alias, changed)

    def _on_component_updated(self, alias, props):
        if alias not in self._shown or 'x' not in props or 'y' not in props:
            return
        dx, dy = self._label_offset(alias)
        self._shown[alias].update(x=props['x'], y=props['y'])
        offset = dragged_offset(self._settings['penetration'], self._view_id)
        offset['x'] = int(props['x']) - dx - self._anchor[0]
        offset['y'] = int(props['y']) - dy - self._anchor[1]
        self._on_moved()
        self.show(self._reading, self._spare_he)
