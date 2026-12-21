"""Loads the mod against stubbed game modules and renders one frame (run with Python 2.7)."""
import importlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest

MODS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src', 'res', 'scripts', 'client', 'gui', 'mods')


class _Event(object):

    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def __isub__(self, handler):
        self.handlers.remove(handler)
        return self

    def __call__(self, *args):
        for handler in list(self.handlers):
            handler(*args)


class FakeGuiFlash(object):

    def __init__(self):
        self.components = {}

    def createComponent(self, alias, compType, props=None, battle=True, lobby=False):
        self.components[alias] = dict(props or {})

    def updateComponent(self, alias, props, params=None):
        self.components[alias].update(props)

    def deleteComponent(self, alias):
        del self.components[alias]


class FakeState(object):

    def __init__(self, left, base):
        self.left, self.base = left, base

    def isReloading(self):
        return self.left > 0

    def getTimeLeft(self):
        return self.left

    def getBaseValue(self):
        return self.base


class FakeAmmo(object):

    def __init__(self):
        self.gun = _Obj(clip=_Obj(size=3), autoReload=_Obj(reloadTime=(12.0, 13.0, 15.0)))
        self.gun.hasAutoReload = lambda: True
        self.gun.hasShellChangeFactor = lambda: True
        self.gun.getShellChangeFactor = lambda: 0.5
        self.gun.isRegularClip = False
        self.gun.getShellDescriptor = lambda _: _Obj(armorDamage=(100.0, 100.0))
        self.shell_change_time = 0.0
        self.shells = (30, 1)
        self.clip_state = FakeState(4.0, 11.7)
        self.onShellsUpdated = _Event()
        self.layout = {}

    def getGunSettings(self):
        return self.gun

    def getCurrentShellCD(self):
        return 1234

    def getCurrentShells(self):
        return self.shells

    def getPartiallyReloadingClipState(self):
        return self.clip_state

    def getShellChangeTime(self):
        return self.shell_change_time

    def getGunReloadingState(self):
        return FakeState(0.0, 0.0)

    def getShellsLayout(self):
        return self.layout.items()


class _Obj(object):

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class FakeCrosshair(object):

    def __init__(self):
        self.position = (1280, 625)
        self.view_id = 1
        self.onCrosshairPositionChanged = _Event()
        self.onCrosshairSizeChanged = _Event()
        self.onCrosshairScaleChanged = _Event()
        self.onCrosshairViewChanged = _Event()
        self.onGunMarkerStateChanged = _Event()

    def getScaleFactor(self):
        return 1.0

    def getSize(self):
        return (2560, 1440)

    def getDisaredPosition(self):
        return self.position

    def getViewID(self):
        return self.view_id

    def move_to(self, x, y):
        self.position = (x, y)
        self.onCrosshairPositionChanged(x, y)


def _install_stubs(guiflash, ammo, crosshair, player_events, callbacks, mechanics):
    def module(name, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
        return mod

    module('BigWorld', callback=lambda delay, fn: callbacks.append(fn) or len(callbacks),
           cancelCallback=lambda cid: None)
    module('PlayerEvents', g_playerEvents=player_events)
    module('constants', TEMPERATURE_GUN_STATE=_Obj(IDLE=0, HEATING=1, COOLING=2, COOLING_DELAY=3),
           STANCE_DANCE_STATE=_Obj(STANCE_MASK=1, STANCE_FIGHT=0, STANCE_TURBO=1, SWITCHING_STANCE=2,
                                   ACTIVE_ABILITY_FIGHT=4, ACTIVE_ABILITY_TURBO=8, ACTIVE_ABILITY_MASK=12,
                                   ENERGY_TIMER_ON=16, ENERGY_SPD_BOOSTED=32, ENGINE_DEAD=64))
    module('items').__path__ = []
    module('items.vehicle_mechanics_types',
           VehicleMechanicKeys=_Obj(OVERHEAT_GUN='overheat', TEMPERATURE_GUN='temperature',
                                                    DUAL_ACCURACY='dualAccuracy', STANCE_DANCE='stanceDance'))
    module('vehicles').__path__ = []
    module('vehicles.mechanics').__path__ = []
    module('vehicles.mechanics.mechanic_helpers', getPlayerVehicleMechanicComponent=mechanics.get,
           getMechanicFromMechanicsParams=lambda params, key: params[key])
    module('debug_utils', LOG_CURRENT_EXCEPTION=lambda: (_ for _ in ()).throw(sys.exc_info()[1]),
           LOG_ERROR=lambda *a: None, LOG_NOTE=lambda *a: None)

    provider = _Obj(shared=_Obj(ammo=ammo, crosshair=crosshair, feedback=_Obj(getVehicleAttrs=lambda: {})),
                    getArenaDP=lambda: _Obj(getNumberOfTeam=lambda: 1))

    class _Descriptor(object):
        def __init__(self, _):
            pass

        def __get__(self, obj, owner):
            return provider

    module('helpers', dependency=module('helpers.dependency', descriptor=_Descriptor))
    module('skeletons')
    module('skeletons.gui')
    module('skeletons.gui.battle_session', IBattleSessionProvider=object)
    gui = module('gui')
    gui.__path__ = []
    mods = module('gui.mods')
    mods.__path__ = [MODS_DIR]
    gui.mods = mods
    battle_control = module('gui.battle_control', avatar_getter=module(
        'gui.battle_control.avatar_getter', isPlayerOnArena=lambda: True, isVehicleAlive=lambda: True))
    battle_control.__path__ = []
    module('gui.battle_control.battle_constants', CROSSHAIR_VIEW_ID=_Obj(ARCADE=1, SNIPER=2, STRATEGIC=3))
    controllers = module('gui.battle_control.controllers')
    controllers.__path__ = []

    class ChatCommandsController(object):
        sent = []
        cooldown = False
        chat_enabled = True
        broadcast_fails = False

        def sendReloadingCommand(self):
            ChatCommandsController.sent.append('game reload command')

    module('gui.battle_control.controllers.chat_cmd_ctrl', ChatCommandsController=ChatCommandsController)
    module('messenger').__path__ = []
    module('messenger.m_constants', PROTO_TYPE=_Obj(BW_CHAT2=2))
    module('messenger.ext', isBattleChatEnabled=lambda: ChatCommandsController.chat_enabled)

    def broadcast(text, channel):
        if ChatCommandsController.broadcast_fails:
            raise RuntimeError('broadcast failed')
        ChatCommandsController.sent.append((text, channel))

    team_chat = _Obj(isBroadcastInCooldown=lambda: ChatCommandsController.cooldown, broadcast=broadcast)

    class _ProtoGetter(object):
        def __init__(self, _):
            pass

        def __call__(self, fn):
            return property(lambda self: _Obj(arenaChat=team_chat))

    module('messenger.proto', proto_getter=_ProtoGetter)
    gambiter = module('gui.mods.gambiter', g_guiFlash=guiflash)
    gambiter.__path__ = []
    mods.gambiter = gambiter
    module('gui.mods.gambiter.flash',
           COMPONENT_ALIGN=_Obj(CENTER='center'),
           COMPONENT_TYPE=_Obj(LABEL='Label', IMAGE='Image'),
           COMPONENT_EVENT=_Obj(UPDATED=_Event()))
    return provider


class FakeModsSettingsApi(object):

    def __init__(self):
        self.templates = {}
        self.settings = {}
        self.callbacks = []

    def setModTemplate(self, linkage, template, callback, buttonHandler=None):
        if self.templates.get(linkage) != template:
            self.templates[linkage] = template
            values = dict((c['varName'], c['value']) for column in ('column1', 'column2')
                          for c in template.get(column, []) if 'varName' in c)
            values['enabled'] = template['enabled']
            self.settings[linkage] = values
        self.callbacks.append(callback)
        return dict(self.settings[linkage])

    def updateModSettings(self, linkage, newSettings):
        self.settings[linkage] = newSettings
        for callback in list(self.callbacks):
            callback(linkage, newSettings)


def _control(type, text, varName, value, tooltip=None, **extra):
    return dict(extra, type=type, text=text, varName=varName, value=value, tooltip=tooltip)


def _install_mods_settings_api():
    api = FakeModsSettingsApi()
    templates = types.ModuleType('gui.modsSettingsApi.templates')
    templates.createLabel = lambda text, tooltip=None, tooltipIcon=None: {'type': 'Label', 'text': text}
    templates.createCheckbox = lambda text, varName, value, tooltip=None, tooltipIcon=None, button=None: _control(
        'CheckBox', text, varName, value, tooltip)
    templates.createSlider = lambda text, varName, value, min, max, interval, format='{{value}}', tooltip=None, \
        tooltipIcon=None, button=None, width=None: _control('Slider', text, varName, value, tooltip, minimum=min,
                                                             maximum=max, snapInterval=interval, format=format)
    package = types.ModuleType('gui.modsSettingsApi')
    package.g_modsSettingsApi = api
    package.templates = templates
    sys.modules['gui.modsSettingsApi'] = package
    sys.modules['gui.modsSettingsApi.templates'] = templates
    return api


class _StubbedGameTest(unittest.TestCase):

    def setUp(self):
        for name in [name for name in sys.modules if name.startswith('gui.mods')]:
            del sys.modules[name]
        self.cwd = os.getcwd()
        self.tmp = tempfile.mkdtemp()
        os.chdir(self.tmp)
        self.guiflash = FakeGuiFlash()
        self.ammo = FakeAmmo()
        self.events = _Obj(onAvatarReady=_Event(), onAvatarBecomeNonPlayer=_Event())
        self.crosshair = FakeCrosshair()
        self.callbacks = []
        self.mechanics = {}
        self.provider = _install_stubs(self.guiflash, self.ammo, self.crosshair, self.events, self.callbacks,
                                       self.mechanics)
        self.player = _Obj(gunRotator=None, isVehicleAlive=True)
        self.clock = [100.0]
        sys.modules['BigWorld'].player = lambda: self.player
        sys.modules['BigWorld'].time = lambda: self.clock[0]

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.tmp)


class ModSmokeTest(_StubbedGameTest):

    def tick_timer(self):
        [callback for callback in self.callbacks if getattr(callback, '__name__', None) == '_tick'][-1]()

    def label(self):
        return self.guiflash.components.get('maksforgeGunnerHud', {})

    def label_position(self):
        return (self.label()['x'], self.label()['y'])

    def crosshair_handlers(self, crosshair):
        return [crosshair.onCrosshairPositionChanged.handlers, crosshair.onCrosshairSizeChanged.handlers,
                crosshair.onCrosshairScaleChanged.handlers, crosshair.onCrosshairViewChanged.handlers]

    def test_renders_one_line_and_writes_default_config(self):
        mod = importlib.import_module("gui.mods.mod_gunner_hud")
        mod.init()
        self.events.onAvatarReady()
        text = self.label()['text']
        self.assertTrue(self.label()['visible'])
        self.assertIn("<font color='#D8D8D8'>1/3</font>", text)
        self.assertTrue(text.endswith("<font color='#D8D8D8'>100</font></font>"))
        self.assertIn("<font color='#FCAF1A'>4.0</font>", text)
        self.assertEqual((self.label()['x'], self.label()['y']), (0, -15))
        self.assertIn("<font color='#D8D8D8'>14.8</font>", text)

        self.crosshair.move_to(1280, 720)
        self.assertEqual((self.label()['x'], self.label()['y']), (0, 80))
        self.assertTrue(os.path.isfile(os.path.join('mods', 'configs', 'gunner_hud', 'config.json')))

        chat_ctrl = sys.modules['gui.battle_control.controllers.chat_cmd_ctrl'].ChatCommandsController
        chat_ctrl().sendReloadingCommand()
        self.assertEqual(chat_ctrl.sent, [('Magazine 1/3, full in 15 s', 0)])
        chat_ctrl.cooldown = True
        chat_ctrl().sendReloadingCommand()
        self.assertEqual(chat_ctrl.sent[-1], 'game reload command')

        self.ammo.shells = (30, 3)
        self.ammo.clip_state = FakeState(0.0, 0.0)
        self.ammo.shell_change_time = 6.75
        self.tick_timer()
        text = self.label()['text']
        self.assertIn("<font color='#C7FE48'>3/3</font>", text)
        self.assertTrue(text.endswith("<font color='#C7FE48'>300</font></font>"))
        self.assertLess(text.index('>10.8<'), text.index('>11.7<'))
        self.assertLess(text.index('>11.7<'), text.index('>13.5<'))
        chat_ctrl.cooldown = False
        chat_ctrl().sendReloadingCommand()
        self.assertEqual(chat_ctrl.sent[-1], ('Magazine 3/3', 0))

        self.ammo.gun.hasAutoReload = lambda: False
        self.tick_timer()
        self.assertFalse(self.label()['visible'])
        mod.fini()
        self.assertEqual(self.guiflash.components, {})
        self.assertEqual(self.crosshair_handlers(self.crosshair), [[], [], [], []])

    def test_follows_each_battles_crosshair_and_lets_go_after_it(self):
        mod = importlib.import_module("gui.mods.mod_gunner_hud")
        mod.init()
        self.events.onAvatarReady()
        old = self.crosshair
        self.events.onAvatarBecomeNonPlayer()
        self.assertEqual(self.crosshair_handlers(old), [[], [], [], []])

        new = FakeCrosshair()
        new.position = (1280, 720)
        self.provider.shared.crosshair = new
        self.events.onAvatarReady()
        self.assertEqual(self.label_position(), (0, 80))
        new.move_to(1300, 720)
        self.assertEqual(self.label_position(), (20, 80))
        old.move_to(1280, 900)
        self.assertEqual(self.label_position(), (20, 80))
        self.assertEqual(self.crosshair_handlers(old), [[], [], [], []])

        mod.fini()
        self.assertEqual(self.crosshair_handlers(new), [[], [], [], []])

    def switch_view(self, view_id):
        self.crosshair.view_id = view_id
        self.crosshair.onCrosshairViewChanged(view_id)

    def drag_panel(self, x, y):
        self.label().update(x=x, y=y)
        sys.modules['gui.mods.gambiter.flash'].COMPONENT_EVENT.UPDATED('maksforgeGunnerHud', {'x': x, 'y': y})

    def test_panel_uses_the_arcade_position_in_sniper_view_until_dragged_there(self):
        mod = importlib.import_module("gui.mods.mod_gunner_hud")
        mod.init()
        self.addCleanup(mod.fini)
        self.crosshair.position = (1280, 720)
        self.events.onAvatarReady()
        self.switch_view(2)
        self.assertEqual(self.label_position(), (0, 80))
        self.assertNotIn('sniper', mod._timer.settings)

        self.drag_panel(40, 200)
        self.assertEqual(mod._timer.settings['sniper'], {'x': 40, 'y': 200})
        self.assertEqual((mod._timer.settings['x'], mod._timer.settings['y']), (0, 80))
        self.assertEqual(sys.modules['gui.mods.gunner_hud.config'].load()['sniper'], {'x': 40, 'y': 200})

        self.switch_view(1)
        self.assertEqual(self.label_position(), (0, 80))
        self.switch_view(2)
        self.assertEqual(self.label_position(), (40, 200))

    def test_carries_the_autoloader_timer_settings_over_and_keeps_the_old_file(self):
        legacy_dir = os.path.join('mods', 'configs', 'autoloader_timer')
        os.makedirs(legacy_dir)
        legacy_path = os.path.join(legacy_dir, 'config.json')
        with open(legacy_path, 'w') as f:
            json.dump({'x': 12, 'y': 141, 'fontSize': 16, 'sniper': {'x': 40, 'y': 200}}, f)

        mod = importlib.import_module("gui.mods.mod_gunner_hud")
        mod.init()
        self.addCleanup(mod.fini)
        self.crosshair.position = (1280, 720)
        self.events.onAvatarReady()
        self.assertEqual(self.label_position(), (12, 141))

        with open(os.path.join('mods', 'configs', 'gunner_hud', 'config.json')) as f:
            migrated = json.load(f)
        self.assertEqual((migrated['x'], migrated['y'], migrated['fontSize']), (12, 141, 16))
        self.assertEqual(migrated['sniper'], {'x': 40, 'y': 200})
        self.assertTrue(migrated['aimTimer']['enabled'])
        self.assertTrue(os.path.isfile(legacy_path))

    def test_runs_from_config_json_without_mods_settings_api(self):
        self.assertNotIn('gui.modsSettingsApi', sys.modules)
        mod = importlib.import_module("gui.mods.mod_gunner_hud")
        mod.init()
        self.addCleanup(mod.fini)
        self.events.onAvatarReady()
        self.assertTrue(self.label()['visible'])
        settings_window = sys.modules['gui.mods.gunner_hud.settings_window']
        self.assertFalse(settings_window.register(mod._timer.settings, lambda values: None))

    def test_existing_gunner_hud_config_wins_over_the_autoloader_timer_one(self):
        for name, position in [('autoloader_timer', {'x': 12, 'y': 141}), ('gunner_hud', {'x': -30, 'y': 90})]:
            os.makedirs(os.path.join('mods', 'configs', name))
            with open(os.path.join('mods', 'configs', name, 'config.json'), 'w') as f:
                json.dump(position, f)
        config_path = os.path.join('mods', 'configs', 'gunner_hud', 'config.json')
        with open(config_path) as f:
            before = f.read()

        mod = importlib.import_module("gui.mods.mod_gunner_hud")
        mod.init()
        self.addCleanup(mod.fini)
        self.crosshair.position = (1280, 720)
        self.events.onAvatarReady()
        self.assertEqual(self.label_position(), (-30, 90))

        with open(config_path) as f:
            self.assertEqual(f.read(), before)


def _slots(*states_and_times):
    schedule = sys.modules['gui.mods.gunner_hud.schedule']
    return [schedule.Slot(number, state, ready_in=ready_in)
            for number, (state, ready_in) in enumerate(states_and_times, 1)]


class ReloadChatTest(_StubbedGameTest):

    def setUp(self):
        super(ReloadChatTest, self).setUp()
        self.reload_chat = importlib.import_module('gui.mods.gunner_hud.reload_chat')
        self.chat_ctrl = sys.modules['gui.battle_control.controllers.chat_cmd_ctrl'].ChatCommandsController
        self.slots = []
        self.reload_chat.install(lambda: self.slots, lambda: True)

    def press_reload(self):
        self.chat_ctrl().sendReloadingCommand()
        return self.chat_ctrl.sent

    def test_empty_magazine_reports_first_shell_and_full_magazine(self):
        self.slots = _slots(('loading', 8.2), ('queued', 20.0), ('queued', 34.5))
        self.assertEqual(self.press_reload(), [('Magazine 0/3, first shell 9 s, full in 35 s', 0)])

    def test_rack_that_cannot_fill_the_magazine_reports_how_far_it_gets(self):
        self.slots = _slots(('loaded', 0.0), ('loading', 8.2), ('no_ammo', 0.0), ('no_ammo', 0.0))
        self.assertEqual(self.press_reload(), [('Magazine 1/4, 2/4 in 9 s', 0)])

    def test_empty_magazine_with_short_rack_reports_how_far_it_gets(self):
        self.slots = _slots(('loading', 4.0), ('queued', 15.2), ('no_ammo', 0.0))
        self.assertEqual(self.press_reload(), [('Magazine 0/3, first shell 4 s, 2/3 in 16 s', 0)])

    def test_out_of_shells_sends_game_command(self):
        self.slots = _slots(('no_ammo', 0.0), ('no_ammo', 0.0), ('no_ammo', 0.0))
        self.assertEqual(self.press_reload(), ['game reload command'])

    def test_chat_disabled_sends_game_command(self):
        self.slots = _slots(('loaded', 0.0), ('loading', 8.2), ('queued', 20.0))
        self.chat_ctrl.chat_enabled = False
        self.assertEqual(self.press_reload(), ['game reload command'])

    def test_error_in_magazine_line_sends_game_command_once(self):
        logged = []
        self.reload_chat.LOG_CURRENT_EXCEPTION = lambda: logged.append(sys.exc_info()[0])
        self.slots = _slots(('loaded', 0.0), ('loading', 8.2), ('queued', 20.0))
        self.chat_ctrl.broadcast_fails = True
        self.assertEqual(self.press_reload(), ['game reload command'])
        self.assertEqual(logged, [RuntimeError])

    def test_second_install_keeps_one_wrapper_and_takes_the_new_callbacks(self):
        self.reload_chat.install(lambda: _slots(('loaded', 0.0), ('loading', 8.2)), lambda: True)
        self.assertIs(self.chat_ctrl.__dict__['sendReloadingCommand'], self.reload_chat._send_reloading_command)
        self.assertEqual(self.press_reload(), [('Magazine 1/2, full in 9 s', 0)])

    def test_uninstall_removes_the_wrapper_when_the_original_was_inherited(self):
        self.reload_chat.uninstall()

        class Child(self.chat_ctrl):
            pass

        self.reload_chat.ChatCommandsController = Child
        self.reload_chat.install(lambda: self.slots, lambda: True)
        self.assertIn('sendReloadingCommand', Child.__dict__)
        self.reload_chat.uninstall()
        self.assertNotIn('sendReloadingCommand', Child.__dict__)
        Child().sendReloadingCommand()
        self.assertEqual(self.chat_ctrl.sent, ['game reload command'])


class ReloadChatLifecycleTest(_StubbedGameTest):

    def setUp(self):
        super(ReloadChatLifecycleTest, self).setUp()
        self.chat_ctrl = sys.modules['gui.battle_control.controllers.chat_cmd_ctrl'].ChatCommandsController
        self.game_method = self.chat_ctrl.__dict__['sendReloadingCommand']
        self.mod = importlib.import_module('gui.mods.mod_gunner_hud')
        self.mod.init()
        self.addCleanup(self.mod.fini)
        self.events.onAvatarReady()

    def press_reload(self):
        del self.chat_ctrl.sent[:]
        self.chat_ctrl().sendReloadingCommand()
        return self.chat_ctrl.sent

    def test_fini_restores_the_games_method_and_init_wraps_it_again(self):
        self.mod.fini()
        self.assertIs(self.chat_ctrl.__dict__['sendReloadingCommand'], self.game_method)
        self.assertEqual(self.press_reload(), ['game reload command'])

        self.mod.init()
        self.events.onAvatarReady()
        self.assertIsNot(self.chat_ctrl.__dict__['sendReloadingCommand'], self.game_method)
        self.assertEqual(self.press_reload(), [('Magazine 1/3, full in 15 s', 0)])

    def wrap_by_another_mod(self):
        ours = self.chat_ctrl.sendReloadingCommand

        def other_mod(controller):
            self.chat_ctrl.sent.append('other mod')
            ours(controller)

        self.chat_ctrl.sendReloadingCommand = other_mod
        return other_mod

    def test_fini_leaves_another_mods_wrapper_and_ours_passes_straight_through(self):
        other_mod = self.wrap_by_another_mod()
        self.mod.fini()
        self.assertIs(self.chat_ctrl.__dict__['sendReloadingCommand'], other_mod)
        self.assertEqual(self.press_reload(), ['other mod', 'game reload command'])

    def test_init_under_another_mods_wrapper_turns_ours_back_on_without_wrapping_again(self):
        other_mod = self.wrap_by_another_mod()
        self.mod.fini()
        self.mod.init()
        self.events.onAvatarReady()
        self.assertIs(self.chat_ctrl.__dict__['sendReloadingCommand'], other_mod)
        self.assertEqual(self.press_reload(), ['other mod', ('Magazine 1/3, full in 15 s', 0)])


class MagazineDamageTest(_StubbedGameTest):

    def setUp(self):
        super(MagazineDamageTest, self).setUp()
        self.mod = importlib.import_module('gui.mods.mod_gunner_hud')
        self.mod.init()
        self.addCleanup(self.mod.fini)
        self.events.onAvatarReady()

    def use_regular_magazine(self):
        self.ammo.gun.hasAutoReload = lambda: False
        self.ammo.gun.isRegularClip = True
        self.ammo.gun.clip.size = 6
        self.ammo.gun.getShellDescriptor = lambda _: _Obj(armorDamage=(390.0, 390.0))

    def render(self, total, in_clip):
        self.ammo.shells = (total, in_clip)
        self.callbacks[-1]()
        return self.guiflash.components['maksforgeGunnerHud']

    def test_partial_regular_magazine_shows_count_then_damage_in_grey(self):
        self.use_regular_magazine()
        text = self.render(20, 4)['text']
        self.assertLess(text.index("<font color='#D8D8D8'>4/6</font>"),
                        text.index("<font color='#D8D8D8'>1560</font>"))

    def test_full_regular_magazine_is_green(self):
        self.use_regular_magazine()
        text = self.render(20, 6)['text']
        self.assertIn("<font color='#C7FE48'>6/6</font>", text)
        self.assertIn("<font color='#C7FE48'>2340</font>", text)

    def test_empty_regular_magazine_shows_amber_count_without_damage(self):
        self.use_regular_magazine()
        text = self.render(20, 0)['text']
        self.assertIn("<font color='#FCAF1A'>0/6</font>", text)
        self.assertEqual(text.count('<font color'), 1)

    def test_regular_magazine_with_no_shells_left_hides_the_line(self):
        self.use_regular_magazine()
        self.assertFalse(self.render(0, 0)['visible'])

    def test_hide_when_full_hides_a_full_regular_magazine_only(self):
        self.use_regular_magazine()
        self.mod._timer.settings['hideWhenFull'] = True
        self.assertFalse(self.render(20, 6)['visible'])
        self.assertTrue(self.render(20, 5)['visible'])

    def test_empty_autoreloader_shows_no_damage(self):
        self.ammo.clip_state = FakeState(4.0, 11.7)
        text = self.render(30, 0)['text']
        self.assertTrue(text.endswith("<font color='#D8D8D8'>0/3</font></font>"))

    def test_magazine_line_off_hides_a_regular_magazine(self):
        self.use_regular_magazine()
        self.mod._timer.settings['magazineLine'] = False
        self.assertFalse(self.render(20, 4)['visible'])

    def test_single_shot_gun_stays_hidden(self):
        self.ammo.gun.hasAutoReload = lambda: False
        self.assertFalse(self.render(30, 1)['visible'])


class GunCoolingTest(_StubbedGameTest):
    IDLE, HEATING, COOLING, COOLING_DELAY = range(4)

    def setUp(self):
        super(GunCoolingTest, self).setUp()
        self.ammo.gun.hasAutoReload = lambda: False
        self.ammo.gun.mechanicsParams = {'overheat': _Obj(tempOverheatOnThreshold=100.0),
                                         'temperature': _Obj(heatingPerShot=9.0)}
        self.ammo.gun.getShellDescriptor = lambda _: _Obj(armorDamage=(80.0, 80.0))
        self.ammo.shells = (300, 300)
        self.mod = importlib.import_module('gui.mods.mod_gunner_hud')
        self.mod.init()
        self.addCleanup(self.mod.fini)
        self.events.onAvatarReady()

    def set_gun(self, state, temperature=0.0, cooling_time=-1.0, overheated=False):
        temperature_state = _Obj(state=state, currentTemperature=temperature,
                                 getCoolingTime=lambda target: cooling_time if target == 0.0 else None)
        params = _Obj(coolingDelay=2.0, coolingPerSec=10.0)
        overheat_state = _Obj(isOverheated=overheated)
        self.mechanics['overheat'] = _Obj(getMechanicState=lambda: overheat_state)
        self.mechanics['temperature'] = _Obj(getMechanicState=lambda: temperature_state,
                                             getComponentParams=lambda: params)
        self.callbacks[-1]()
        return self.guiflash.components['maksforgeGunnerHud']

    def test_locked_gun_hides_the_line(self):
        self.set_gun(self.COOLING_DELAY, 40.0, cooling_time=12.4)
        self.assertFalse(self.set_gun(self.COOLING, 90.0, cooling_time=30.0, overheated=True)['visible'])

    def test_warm_gun_shows_time_until_cold_then_damage_of_the_shots_left(self):
        label = self.set_gun(self.COOLING_DELAY, 40.0, cooling_time=12.4)
        self.assertTrue(label['visible'])
        self.assertLess(label['text'].index("<font color='#A8A8A8'>12.4</font>"),
                        label['text'].index("<font color='#D8D8D8'>560</font>"))

    def test_heating_gun_counts_the_delay_and_all_its_heat(self):
        label = self.set_gun(self.HEATING, 50.0)
        self.assertIn("<font color='#A8A8A8'>7.0</font>", label['text'])
        self.assertIn("<font color='#D8D8D8'>480</font>", label['text'])

    def test_cold_gun_shows_full_burst_damage_in_green(self):
        label = self.set_gun(self.IDLE)
        self.assertTrue(label['visible'])
        self.assertIn("<font color='#C7FE48'>960</font>", label['text'])

    def test_last_sliver_of_heat_still_allows_one_shot(self):
        label = self.set_gun(self.COOLING_DELAY, 99.0, cooling_time=20.0)
        self.assertIn("<font color='#D8D8D8'>80</font>", label['text'])

    def test_damage_is_capped_by_the_shells_left(self):
        self.ammo.shells = (3, 3)
        self.assertIn("<font color='#C7FE48'>240</font>", self.set_gun(self.IDLE)['text'])

    def test_hide_when_full_hides_a_cold_gun_only(self):
        self.mod._timer.settings['hideWhenFull'] = True
        self.assertFalse(self.set_gun(self.IDLE)['visible'])
        self.assertTrue(self.set_gun(self.COOLING_DELAY, 40.0, cooling_time=12.4)['visible'])

    def test_ares_line_off_hides_the_line(self):
        self.mod._timer.settings['aresLine'] = False
        self.assertFalse(self.set_gun(self.COOLING_DELAY, 40.0, cooling_time=12.4)['visible'])

    def test_no_loaded_shell_on_a_cold_gun_hides_the_line(self):
        self.ammo.getCurrentShellCD = lambda: None
        self.assertFalse(self.set_gun(self.IDLE)['visible'])

    def test_reload_command_stays_the_games_own(self):
        self.set_gun(self.COOLING, 90.0, overheated=True)
        chat_ctrl = sys.modules['gui.battle_control.controllers.chat_cmd_ctrl'].ChatCommandsController
        del chat_ctrl.sent[:]
        chat_ctrl().sendReloadingCommand()
        self.assertEqual(chat_ctrl.sent, ['game reload command'])


class _Vec(object):

    def __init__(self, x):
        self.x = x

    def __sub__(self, other):
        return _Vec(self.x - other.x)

    @property
    def length(self):
        return abs(self.x)


class PenetrationTest(_StubbedGameTest):
    CLIENT, SERVER = 1, 2
    CLIENT_MODE, SERVER_MODE = 2, 4

    def setUp(self):
        super(PenetrationTest, self).setUp()
        self.ammo.gun.hasAutoReload = lambda: False

        class Vehicle(object):
            def __init__(self, team, plates, health=1000):
                self.publicInfo = {'team': team}
                self.health = health
                self.plates = plates

            def collideSegmentExt(self, start, end):
                return self.plates

        class DestructibleEntity(object):
            pass

        class Results(object):
            _SHELL_EXTRA_DATA = {'AP': _Obj(hasPenetrationLoss=False), 'HE': _Obj(hasPenetrationLoss=False)}

            @classmethod
            def _getAllCollisionDetails(cls, position, direction, entity):
                return entity.collideSegmentExt(position, direction)

            @classmethod
            def _computePiercingPowerRandomization(cls, shell):
                return (87.5, 112.5)

            @classmethod
            def _computePenetrationArmor(cls, shell, cos, mat):
                return mat.armor / cos

            @classmethod
            def _shouldRicochet(cls, shell, cos, mat):
                return False

            @classmethod
            def getShotResult(cls, state, team, multiplier):
                return 3

        self.Vehicle = Vehicle
        self.Results = Results
        sys.modules['Vehicle'] = types.ModuleType('Vehicle')
        sys.modules['Vehicle'].Vehicle = Vehicle
        sys.modules['DestructibleEntity'] = types.ModuleType('DestructibleEntity')
        sys.modules['DestructibleEntity'].DestructibleEntity = DestructibleEntity
        aih = types.ModuleType('AvatarInputHandler')
        aih.__path__ = []
        sys.modules['AvatarInputHandler'] = aih
        aih.gun_marker_ctrl = sys.modules['AvatarInputHandler.gun_marker_ctrl'] = types.ModuleType('gun_marker_ctrl')
        aih.gun_marker_ctrl.computePiercingPowerAtDist = lambda pp, dist, max_dist, multiplier: pp[0] * multiplier
        aih.gun_marker_ctrl._CrosshairShotResults = Results
        self.marker_flags = [self.CLIENT_MODE]
        flags = self.marker_flags

        class Binding(object):
            def __get__(self, instance, owner):
                return _Obj(value=flags[0])

        aih.aih_global_binding = sys.modules['AvatarInputHandler.aih_global_binding'] = types.ModuleType(
            'aih_global_binding')
        aih.aih_global_binding.BINDING_ID = _Obj(GUN_MARKERS_FLAGS=7)
        aih.aih_global_binding.bindRO = lambda binding_id: Binding()
        sys.modules['aih_constants'] = types.ModuleType('aih_constants')
        sys.modules['aih_constants'].GUN_MARKER_TYPE = _Obj(CLIENT=self.CLIENT, SERVER=self.SERVER, DUAL_ACC=3)
        sys.modules['aih_constants'].GUN_MARKER_FLAG = _Obj(CLIENT_MODE_ENABLED=self.CLIENT_MODE,
                                                            SERVER_MODE_ENABLED=self.SERVER_MODE)
        components = sys.modules['items.components'] = types.ModuleType('items.components')
        components.__path__ = []
        components.component_constants = sys.modules['items.components.component_constants'] = types.ModuleType(
            'component_constants')
        components.component_constants.MODERN_HE_PIERCING_POWER_REDUCTION_FACTOR_FOR_SHIELDS = 3.0
        components.component_constants.MODERN_HE_DAMAGE_ABSORPTION_FACTOR = 0.0
        sys.modules['constants'].SHELL_TYPES = _Obj(HIGH_EXPLOSIVE='HE')
        sys.modules['constants'].SHELL_MECHANICS_TYPE = _Obj(MODERN='modern')
        self.ap = self.shot('AP', 200.0, 1)
        self.he = self.shot('HE', 350.0, 2)
        self.load(self.ap, [self.ap])
        self.player.getOwnVehiclePosition = lambda: _Vec(0.0)
        self.mod = importlib.import_module('gui.mods.mod_gunner_hud')
        self.mod.init()
        self.addCleanup(self.mod.fini)
        self.events.onAvatarReady()

    @staticmethod
    def shot(kind, piercing_power, shell_cd, mechanics='legacy'):
        shell = _Obj(kind=kind, compactDescr=shell_cd,
                     type=_Obj(mechanics=mechanics, shieldPenetration=True, maxDamage=400.0))
        return _Obj(shell=shell, piercingPower=(piercing_power, piercing_power), maxDistance=720.0)

    def load(self, loaded, shots, counts=None):
        slot = _Obj(isMainInstallation=lambda: True)
        self.player.getVehicleDescriptor = lambda: _Obj(shot=loaded, gun=_Obj(shots=shots), gunInstallations=[slot])
        self.ammo.layout = dict((s.shell.compactDescr, (count, 0))
                                for s, count in zip(shots, counts or [30] * len(shots)))

    def aim_at(self, team=2, armor=200.0, at=None, marker=CLIENT, hp=True):
        plates = [_Obj(dist=0.0, hitAngleCos=1.0, compName='hull',
                       matInfo=_Obj(kind=1, armor=armor, vehicleDamageFactor=1.0 if hp else 0.0, useHitAngle=True,
                                    collideOnceOnly=False, extra=None))]
        state = _Obj(collData=_Obj(entity=self.Vehicle(team, plates)), gunInstallationIndex=0,
                     position=_Vec(100.0), direction=_Vec(1.0))
        self.crosshair.onGunMarkerStateChanged(marker, state, None)
        if at is not None:
            self.clock[0] = at
        self.callbacks[-1]()
        return self.labels()

    def labels(self):
        return (self.guiflash.components['maksforgeGunnerHudPen2Bottom'],
                self.guiflash.components['maksforgeGunnerHudPen1Top'])

    def spare_he(self):
        return self.guiflash.components['maksforgeGunnerHudPen3SpareHe']

    def test_stacks_the_armor_over_the_chance_under_the_dot(self):
        chance, armor = self.aim_at(armor=200.0)
        self.assertIn("size='20' color='#FCAF1A'><b>200</b>", armor['text'])
        self.assertIn("size='15' color='#FCAF1A'><b>pen est. 50%</b>", chance['text'])
        self.assertEqual((armor['x'], armor['y'], chance['x'], chance['y']), (0, -65, 0, -45))
        self.assertNotIn('glowfilter', armor)

    def test_logs_each_change_of_the_row_beside_the_game_reticle(self):
        timer_module = sys.modules['gui.mods.gunner_hud.timer']
        notes = []
        original = timer_module.LOG_NOTE
        timer_module.LOG_NOTE = notes.append
        self.addCleanup(setattr, timer_module, 'LOG_NOTE', original)
        self.aim_at(armor=200.0, at=100.0)
        self.aim_at(armor=201.0, at=100.1)
        self.assertEqual(notes, ['[gunner_hud] penetration shown 200 / pen est. 50%, now 200 / pen est. 50%, game reticle orange'])

    def test_hidden_on_allies_and_without_a_target(self):
        self.assertFalse(self.aim_at(team=1)[0]['visible'])
        self.callbacks[-1]()
        self.assertFalse(self.labels()[0]['visible'])

    def test_lingers_briefly_after_the_aim_point_leaves_the_target(self):
        self.aim_at(armor=200.0, at=100.0)
        self.crosshair.onGunMarkerStateChanged(1, _Obj(collData=None), None)
        self.clock[0] = 100.2
        self.callbacks[-1]()
        self.assertTrue(self.labels()[0]['visible'])
        self.clock[0] = 100.5
        self.callbacks[-1]()
        self.assertFalse(self.labels()[0]['visible'])

    def test_a_sure_penetration_is_green_and_stays_bright(self):
        self.aim_at(armor=100.0, at=100.0)
        chance, armor = self.aim_at(armor=100.0, at=101.0)
        self.assertIn("color='#C7FE48'><b>pen est. 100%</b>", chance['text'])
        self.assertIn("color='#C7FE48'><b>100</b>", armor['text'])
        self.assertNotIn('alpha', chance)

    def test_too_thick_is_red(self):
        self.assertIn("color='#FF5247'><b>pen est. 0%</b>", self.aim_at(armor=300.0)[0]['text'])

    def test_no_damage_sits_under_the_millimetres_the_shell_went_through(self):
        chance, armor = self.aim_at(armor=20.0, hp=False)
        self.assertIn("size='20' color='#FF5247'><b>20</b>", armor['text'])
        self.assertIn("size='15' color='#FF5247'><b>no damage</b>", chance['text'])

    def test_a_word_alone_moves_up_to_the_top_line(self):
        self.Results._shouldRicochet = classmethod(lambda cls, shell, cos, mat: True)
        chance, armor = self.aim_at(armor=50.0)
        self.assertIn("size='15' color='#FF5247'><b>ricochet</b>", armor['text'])
        self.assertFalse(chance['visible'])

    def test_uses_the_gun_piercing_bonus(self):
        self.assertIn('>pen est. 60%<', self.aim_at(armor=195.0, at=100.0)[0]['text'])
        self.provider.shared.feedback.getVehicleAttrs = lambda: {'gunPiercing': 1.125}
        self.aim_at(armor=195.0, at=100.1)
        self.assertIn('>pen est. 100%<', self.aim_at(armor=195.0, at=100.4)[0]['text'])

    def test_hidden_once_your_own_tank_is_destroyed(self):
        self.assertTrue(self.aim_at(armor=200.0, at=100.0)[0]['visible'])
        self.player.isVehicleAlive = False
        self.assertFalse(self.aim_at(armor=200.0, at=100.1)[0]['visible'])

    def test_follows_the_client_marker_while_the_game_shows_it(self):
        self.marker_flags[0] = self.CLIENT_MODE | self.SERVER_MODE
        self.aim_at(armor=200.0, at=100.0)
        self.assertIn('>pen est. 50%<', self.aim_at(armor=300.0, at=100.1, marker=self.SERVER)[0]['text'])

    def test_follows_the_server_marker_when_only_it_is_shown(self):
        self.marker_flags[0] = self.SERVER_MODE
        self.aim_at(armor=200.0, at=100.0, marker=self.SERVER)
        self.assertIn('>pen est. 50%<', self.aim_at(armor=300.0, at=100.1)[0]['text'])

    def test_unconfigured_armor_reads_as_unknown_in_grey(self):
        chance, armor = self.aim_at(armor=None, hp=False)
        self.assertIn("color='#A8A8A8'><b>?</b>", armor['text'])
        self.assertFalse(chance['visible'])

    def load_he(self, **shell_type):
        he = _Obj(shell=_Obj(kind='HE', compactDescr=3, type=_Obj(**shell_type)), piercingPower=(200.0, 180.0),
                  maxDistance=720.0)
        self.load(he, [self.ap, he])

    def test_a_modern_he_shell_that_cannot_penetrate_reads_a_grey_he_zero(self):
        self.load_he(mechanics='modern', shieldPenetration=True, maxDamage=400.0)
        self.assert_he_never_claims_no_damage()

    def test_a_legacy_he_shell_that_cannot_penetrate_reads_a_grey_he_zero(self):
        self.load_he(mechanics='legacy')
        self.assert_he_never_claims_no_damage()

    def assert_he_never_claims_no_damage(self):
        chance, armor = self.aim_at(armor=300.0)
        self.assertIn("color='#A8A8A8'><b>HE pen est. 0%</b>", chance['text'])
        self.assertIn("color='#D8D8D8'><b>300</b>", armor['text'])
        self.assertFalse(self.spare_he()['visible'])
        self.assertIn('>no pen<', self.aim_at(armor=300.0, hp=False)[0]['text'])

    def test_a_carried_he_shell_that_would_penetrate_shows_a_grey_line_under_the_chance(self):
        self.load(self.ap, [self.ap, self.he])
        chance, armor = self.aim_at(armor=300.0)
        self.assertIn('>pen est. 0%<', chance['text'])
        self.assertTrue(self.spare_he()['visible'])
        self.assertIn("size='15' color='#D8D8D8'><b>HE pen est. 100%</b>", self.spare_he()['text'])
        self.assertEqual((self.spare_he()['x'], self.spare_he()['y']), (0, -30))

    def test_the_he_line_shows_hes_own_chance(self):
        self.load(self.ap, [self.ap, self.shot('HE', 340.0, 2)])
        self.aim_at(armor=340.0)
        self.assertIn('>HE pen est. 50%<', self.spare_he()['text'])

    def test_the_best_of_several_carried_he_shells_counts(self):
        self.load(self.ap, [self.ap, self.shot('HE', 250.0, 2), self.shot('HE', 400.0, 4)])
        self.aim_at(armor=300.0)
        self.assertIn('>HE pen est. 100%<', self.spare_he()['text'])

    def test_no_he_line_when_none_is_left_or_it_would_not_penetrate(self):
        self.load(self.ap, [self.ap, self.he], counts=[30, 0])
        self.aim_at(armor=300.0, at=100.0)
        self.assertFalse(self.spare_he()['visible'])
        self.load(self.ap, [self.ap, self.he])
        self.aim_at(armor=400.0, at=101.0)
        self.assertFalse(self.spare_he()['visible'])

    def test_the_he_line_goes_at_once_when_he_stops_penetrating(self):
        self.load(self.ap, [self.ap, self.he])
        self.aim_at(armor=300.0, at=100.0)
        self.aim_at(armor=300.0, at=101.0)
        self.assertTrue(self.spare_he()['visible'])
        self.aim_at(armor=400.0, at=101.1)
        self.assertFalse(self.spare_he()['visible'])

    def test_the_he_line_goes_at_once_when_he_is_loaded(self):
        self.load(self.ap, [self.ap, self.he])
        self.aim_at(armor=300.0, at=100.0)
        self.assertTrue(self.spare_he()['visible'])
        self.load(self.he, [self.ap, self.he])
        self.aim_at(armor=300.0, at=100.1)
        self.assertFalse(self.spare_he()['visible'])

    def test_the_he_line_stays_off_on_a_second_gun(self):
        self.load(self.ap, [self.ap, self.he])
        slot = _Obj(isMainInstallation=lambda: False, gun=_Obj(shots=[self.ap]))
        self.player.getVehicleDescriptor = lambda: _Obj(shot=self.ap, gun=_Obj(shots=[self.ap, self.he]),
                                                        gunInstallations=[slot])
        self.aim_at(armor=300.0)
        self.assertFalse(self.spare_he()['visible'])

    def test_the_he_line_moves_up_under_a_word_alone(self):
        self.Results._shouldRicochet = classmethod(lambda cls, shell, cos, mat: shell.kind != 'HE')
        self.load(self.ap, [self.ap, self.he])
        chance, armor = self.aim_at(armor=50.0)
        self.assertIn('>ricochet<', armor['text'])
        self.assertFalse(chance['visible'])
        self.assertEqual((self.spare_he()['y'], self.spare_he()['visible']), (-45, True))

    def test_the_he_line_is_logged_with_the_row(self):
        timer_module = sys.modules['gui.mods.gunner_hud.timer']
        notes = []
        original = timer_module.LOG_NOTE
        timer_module.LOG_NOTE = notes.append
        self.addCleanup(setattr, timer_module, 'LOG_NOTE', original)
        self.load(self.ap, [self.ap, self.he])
        self.aim_at(armor=300.0)
        row = '300 / pen est. 0% / HE pen est. 100%'
        self.assertEqual(notes, ['[gunner_hud] penetration shown %s, now %s, game reticle orange' % (row, row)])

    def test_the_he_line_setting_off_hides_it(self):
        self.mod._timer.settings['penetration']['spareHe'] = False
        self.load(self.ap, [self.ap, self.he])
        self.aim_at(armor=300.0)
        self.assertFalse(self.spare_he()['visible'])

    def test_hidden_in_artillery_view(self):
        self.crosshair.view_id = 3
        self.crosshair.onCrosshairViewChanged(3)
        self.assertFalse(self.aim_at()[0]['visible'])

    def test_setting_off_removes_both_labels(self):
        self.mod._timer.settings['penetration']['enabled'] = False
        self.mod._timer.apply_settings()
        self.assertFalse([alias for alias in self.guiflash.components if 'GunnerHudPen' in alias])


class StanceChargeTest(_StubbedGameTest):
    TURBO, SWITCHING, ACTIVE_FIGHT, ACTIVE_TURBO, TIMER_ON, BOOSTED = 1, 2, 4, 8, 16, 32

    def setUp(self):
        super(StanceChargeTest, self).setUp()
        self.ammo.gun.hasAutoReload = lambda: False
        self.crosshair.position = (1280, 720)
        self.params = _Obj(gainEnergyTime=1.0, gainFightEnergyPoints=0.6, gainTurboEnergyPoints=0.6,
                           gainTurboEnergyBonusPoints=4.0, activeFightCost=100.0, activeTurboCost=100.0)
        self.mod = importlib.import_module('gui.mods.mod_gunner_hud')
        self.mod.init()
        self.addCleanup(self.mod.fini)
        self.events.onAvatarReady()

    def label(self, stance='fight'):
        return self.guiflash.components['maksforgeGunnerHudCharge' + stance.capitalize()]

    def show(self, flags, fight=0.0, turbo=0.0, at=None):
        state = _Obj(state=flags, params=self.params, energyFight=fight, energyTurbo=turbo)
        self.mechanics['stanceDance'] = _Obj(getMechanicState=lambda: state)
        if at is not None:
            self.clock[0] = at
        self.callbacks[-1]()
        return self.label('fight'), self.label('turbo')

    def test_tank_without_stances_shows_nothing(self):
        self.callbacks[-1]()
        self.assertFalse(self.label('fight')['visible'])
        self.assertFalse(self.label('turbo')['visible'])

    def test_fight_stance_is_amber_on_the_left_and_turbo_grey_on_the_right(self):
        fight, turbo = self.show(self.TIMER_ON, fight=40.0, turbo=70.0)
        self.assertIn("<font color='#FCAF1A'>100 s</font>", fight['text'])
        self.assertIn("<font color='#A8A8A8'>50 s</font>", turbo['text'])
        self.assertEqual((fight['x'], fight['y']), (-210, 71))
        self.assertEqual((turbo['x'], turbo['y']), (210, 71))

    def test_turbo_stance_adds_the_speed_bonus_while_boosted(self):
        fight, turbo = self.show(self.TURBO | self.TIMER_ON, fight=70.0, turbo=44.0)
        self.assertIn("<font color='#FCAF1A'>94 s</font>", turbo['text'])
        self.assertIn("<font color='#A8A8A8'>50 s</font>", fight['text'])
        self.assertIn('>13 s<', self.show(self.TURBO | self.TIMER_ON | self.BOOSTED, fight=70.0, turbo=44.0)[1]['text'])

    def test_grey_stance_ignores_the_speed_bonus_it_would_not_get(self):
        turbo = self.show(self.TIMER_ON | self.BOOSTED, turbo=44.0)[1]
        self.assertIn('>94 s<', turbo['text'])

    def test_counts_down_between_server_updates_and_drops_on_a_hit(self):
        self.show(self.TIMER_ON, fight=40.0, at=100.0)
        self.assertIn('>98 s<', self.show(self.TIMER_ON, fight=40.0, at=102.5)[0]['text'])
        self.assertIn('>75 s<', self.show(self.TIMER_ON, fight=55.0, at=102.6)[0]['text'])

    def test_countdown_stays_at_one_second_until_the_game_reports_enough_energy(self):
        self.show(self.TIMER_ON, fight=99.4, at=100.0)
        self.assertIn('>1 s<', self.show(self.TIMER_ON, fight=99.4, at=105.0)[0]['text'])
        self.assertFalse(self.show(self.TIMER_ON, fight=100.0, at=105.1)[0]['visible'])

    def test_grey_stance_holds_its_time_while_its_energy_is_unchanged(self):
        for at in (100.0, 110.0, 160.0):
            self.assertIn('>50 s<', self.show(self.TIMER_ON, fight=40.0, turbo=70.0, at=at)[1]['text'])

    def logged_rates(self):
        timer_module = sys.modules['gui.mods.gunner_hud.timer']
        notes = []
        original = timer_module.LOG_NOTE
        timer_module.LOG_NOTE = notes.append
        self.addCleanup(setattr, timer_module, 'LOG_NOTE', original)
        return notes

    def test_measured_rate_starts_again_after_the_ability_is_spent(self):
        notes = self.logged_rates()
        self.show(self.TURBO | self.TIMER_ON, turbo=40.0, at=100.0)
        self.show(self.TURBO | self.TIMER_ON | self.ACTIVE_TURBO, turbo=40.0, at=101.0)
        self.show(self.TURBO | self.TIMER_ON, turbo=0.0, at=102.0)
        self.show(self.TURBO | self.TIMER_ON | self.BOOSTED, turbo=3.0, at=107.0)
        self.assertTrue(notes[-1].endswith('measured since last 0.60/s'), notes[-1])

    def test_measured_rate_starts_again_after_waiting_at_full(self):
        notes = self.logged_rates()
        self.show(self.TURBO | self.TIMER_ON, turbo=40.0, at=100.0)
        self.show(self.TURBO | self.TIMER_ON, turbo=100.0, at=150.0)
        self.show(self.TURBO | self.TIMER_ON | self.BOOSTED, turbo=100.0, at=200.0)
        self.assertTrue(notes[-1].endswith('measured since last n/a'), notes[-1])

    def test_measured_rate_starts_again_when_energy_drops(self):
        notes = self.logged_rates()
        self.show(self.TURBO | self.TIMER_ON, turbo=40.0, at=100.0)
        self.show(self.TURBO | self.TIMER_ON, turbo=0.0, at=102.0)
        self.show(self.TURBO | self.TIMER_ON | self.BOOSTED, turbo=3.0, at=107.0)
        self.assertTrue(notes[-1].endswith('measured since last 0.60/s'), notes[-1])

    def test_hides_a_ready_or_running_ability_and_both_while_switching(self):
        fight, turbo = self.show(self.TIMER_ON, fight=100.0, turbo=40.0)
        self.assertFalse(fight['visible'])
        self.assertTrue(turbo['visible'])
        fight, turbo = self.show(self.TIMER_ON | self.ACTIVE_FIGHT, fight=0.0, turbo=40.0)
        self.assertFalse(fight['visible'])
        self.assertTrue(turbo['visible'])
        self.assertFalse(any(label['visible'] for label in self.show(self.TIMER_ON | self.SWITCHING, 40.0, 40.0)))
        self.assertFalse(self.show(0, fight=40.0)[0]['visible'])

    def test_setting_off_removes_both_labels(self):
        self.mod._timer.settings['abilityCharge']['enabled'] = False
        self.mod._timer.apply_settings()
        self.assertFalse([alias for alias in self.guiflash.components if 'Charge' in alias])

    def test_dragging_saves_each_labels_own_offset(self):
        self.show(self.TIMER_ON, fight=40.0)
        self.label('turbo').update(x=300, y=80)
        sys.modules['gui.mods.gambiter.flash'].COMPONENT_EVENT.UPDATED('maksforgeGunnerHudChargeTurbo', {'x': 300, 'y': 80})
        charge = self.mod._timer.settings['abilityCharge']
        self.assertEqual(charge['turbo'], {'x': 300, 'y': 80})
        self.assertEqual(charge['fight'], {'x': -210, 'y': 71})


class AimTimerTest(_StubbedGameTest):

    def setUp(self):
        super(AimTimerTest, self).setUp()
        self.ammo.gun.hasAutoReload = lambda: False
        self.crosshair.position = (1280, 720)
        self.player.gunRotator = _Obj(_VehicleGunRotator__dispersionAngles=[0.4, 0.2, 0.4, 0.2])
        self.player._PlayerAvatar__dispersionInfo = [1.0, 0.0, 0.0, 0.0, 0.0, 2.0]
        self.player._PlayerAvatar__getDetailedVehicleDescriptor = lambda: _Obj(gun=_Obj(shotDispersionAngle=0.2,
                                                                                         tags=frozenset()))
        self.mod = importlib.import_module('gui.mods.mod_gunner_hud')
        self.mod.init()
        self.addCleanup(self.mod.fini)
        self.events.onAvatarReady()

    def alias(self, name):
        return getattr(sys.modules['gui.mods.gunner_hud.aim_view'], name.upper())

    def part(self, name):
        return self.guiflash.components[self.alias(name)]

    def visible(self, name):
        return self.part(name).get('visible')

    def drag(self, alias, x, y):
        self.guiflash.components[alias].update(x=x, y=y)
        sys.modules['gui.mods.gambiter.flash'].COMPONENT_EVENT.UPDATED(alias, {'x': x, 'y': y})

    def tick(self, angles=None, at=None):
        if angles is not None:
            self.player.gunRotator._VehicleGunRotator__dispersionAngles = angles
        if at is not None:
            self.clock[0] = at
        self.callbacks[-1]()

    def test_normal_gun_aiming_shows_amber_seconds_half_bar_and_percent(self):
        self.assertIn("size='13' color='#FCAF1A'>1.4 s<", self.part('Seconds')['text'])
        self.assertEqual(self.part('Seconds')['alpha'], 0.9)
        self.assertIn("size='12' color='#FCAF1A'>50%<", self.part('Percent')['text'])
        self.assertEqual(self.part('Percent')['alpha'], 0.7)
        self.assertEqual((self.part('Track')['x'], self.part('Track')['y']), (150, 0))
        self.assertEqual((self.part('Track')['width'], self.part('Track')['height'], self.part('Track')['alpha']),
                         (10, 64, 0.35))
        self.assertEqual((self.part('Fill')['width'], self.part('Fill')['height']), (10, 32))
        self.assertEqual(self.part('Fill')['y'], 16)
        self.assertEqual(self.part('Fill')['alpha'], 0.85)
        self.assertIn('amber.png', self.part('Fill')['image'])
        self.assertFalse(self.visible('Limit'))
        self.assertFalse(self.visible('Locked'))
        self.assertFalse(self.visible('Cooldown'))

    def test_bar_has_no_outline(self):
        aliases = [alias for alias in self.guiflash.components if alias.startswith('maksforgeGunnerHudAim')]
        self.assertFalse([alias for alias in aliases if 'Outline' in alias])
        self.assertEqual([alias for alias in aliases if 'light.png' in self.guiflash.components[alias].get('image', '')],
                         [self.alias('Limit')])

    def test_labels_follow_the_text_size_setting(self):
        self.mod._timer.settings['fontSize'] = 20
        self.tick(at=100.1)
        self.assertIn("size='19'", self.part('Seconds')['text'])
        self.assertIn("size='18'", self.part('Percent')['text'])

    def test_aiming_up_moves_the_bar_smoothly(self):
        self.tick([0.25, 0.2, 0.25, 0.2], at=100.1)
        self.assertEqual(self.part('Fill')['height'], 38)
        self.assertIn('>50%<', self.part('Percent')['text'])
        self.tick(at=100.2)
        self.assertEqual(self.part('Fill')['height'], 43)
        self.assertIn('>65%<', self.part('Percent')['text'])

    def test_normal_gun_aimed_hides_seconds_turns_green_then_fades(self):
        self.tick([0.2, 0.2, 0.2, 0.2], at=100.1)
        self.assertFalse(self.visible('Seconds'))
        self.assertIn("color='#C7FE48'>100%<", self.part('Percent')['text'])
        self.assertEqual(self.part('Fill')['height'], 64)
        self.assertIn('green.png', self.part('Fill')['image'])
        self.assertEqual((self.part('Fill')['alpha'], self.part('Track')['alpha'], self.part('Percent')['alpha']),
                         (0.9, 0.35, 0.7))
        self.tick(at=100.4)
        self.assertEqual(self.part('Fill')['alpha'], 0.9)
        self.tick(at=100.6)
        self.assertEqual((self.part('Fill')['alpha'], self.part('Track')['alpha'], self.part('Percent')['alpha']),
                         (0.625, 0.25, 0.525))
        self.tick(at=100.8)
        self.assertEqual((self.part('Fill')['alpha'], self.part('Track')['alpha'], self.part('Percent')['alpha']),
                         (0.35, 0.15, 0.35))
        self.assertTrue(self.visible('Percent'))
        self.assertIn('>100%<', self.part('Percent')['text'])

    def test_type_71_counts_down_the_cooldown_then_aims_the_accurate_circle(self):
        type_71_gun = _Obj(shotDispersionAngle=0.24, tags=frozenset(['dualAccuracy']),
                           dualAccuracy=_Obj(afterShotDispersionAngle=0.4, coolingDelay=4.0))
        self.player._PlayerAvatar__getDetailedVehicleDescriptor = lambda: _Obj(gun=type_71_gun)
        self.tick([0.24, 0.24, 0.24, 0.4], at=90.0)
        self.tick([0.5, 0.4, 0.5, 0.4], at=100.0)
        self.tick(at=101.0)
        self.assertIn("color='#A8A8A8'>3.0 s<", self.part('Cooldown')['text'])
        self.assertIn("color='#FCAF1A'>80%<", self.part('Percent')['text'])
        self.assertEqual(self.part('Limit')['y'], int(round(32 - 64 * 0.6)))
        self.assertEqual((self.part('Limit')['width'], self.part('Limit')['height'], self.part('Limit')['alpha']),
                         (16, 2, 0.5))
        self.assertTrue(self.visible('Locked'))
        self.assertEqual((self.part('Locked')['height'], self.part('Locked')['alpha']), (26, 0.5))
        self.assertIn('grey.png', self.part('Locked')['image'])

        self.tick([0.3, 0.24, 0.3, 0.4], at=103.5)
        self.assertFalse(self.visible('Locked'))
        self.assertFalse(self.visible('Cooldown'))
        self.assertTrue(self.visible('Limit'))
        self.assertIn("color='#C7FE48'>133%<", self.part('Percent')['text'])
        self.assertIn("color='#FCAF1A'>0.4 s<", self.part('Seconds')['text'])
        self.assertIn('green.png', self.part('Fill')['image'])
        self.assertEqual(self.part('Fill')['height'], 38)
        self.assertEqual((self.part('Gain')['height'], self.part('Gain')['alpha']), (13, 0.85))
        self.assertIn('cyan.png', self.part('Gain')['image'])

        self.tick([0.24, 0.24, 0.24, 0.4], at=104.0)
        self.assertIn("color='#C7FE48'>167%<", self.part('Percent')['text'])
        self.assertFalse(self.visible('Seconds'))
        self.assertEqual(self.part('Gain')['height'], 26)
        self.tick(at=104.7)
        self.assertEqual((self.part('Gain')['alpha'], self.part('Fill')['alpha']), (0.6, 0.35))
        self.assertIn('>167%<', self.part('Percent')['text'])

        self.tick([0.5, 0.4, 0.5, 0.4], at=110.0)
        self.tick(at=111.0)
        self.assertIn('>2.5 s<', self.part('Cooldown')['text'])

        self.ammo.onShellsUpdated(1234, 30, 1, 0)
        self.clock[0] = 112.0
        self.ammo.onShellsUpdated(1234, 29, 1, 0)
        self.tick(at=112.5)
        self.assertIn('>3.0 s<', self.part('Cooldown')['text'])

    def damage(self, multiplier, **device_states):
        self.player.deviceStates = device_states
        self.player._PlayerAvatar__dispersionInfo[0] = multiplier

    def test_damaged_gun_reads_the_real_percent_in_red_under_a_red_cap(self):
        self.tick([0.2, 0.2, 0.2, 0.2], at=100.1)
        self.assertFalse(self.visible('Penalty'))
        self.damage(1.25, gun='critical')
        self.tick([0.25, 0.25, 0.25, 0.25], at=100.2)
        self.assertIn("color='#FF5247'>80%<", self.part('Percent')['text'])
        self.assertEqual(self.part('Percent')['alpha'], 0.85)
        self.assertTrue(self.visible('Penalty'))
        self.assertIn('red.png', self.part('Penalty')['image'])
        self.assertEqual((self.part('Penalty')['height'], self.part('Penalty')['y']), (13, int(round(-32 + 6.5))))
        self.assertEqual(self.part('Penalty')['alpha'], 0.6)
        self.assertIn('green.png', self.part('Fill')['image'])
        self.assertEqual(self.part('Fill')['height'], 51)
        self.assertFalse(self.visible('Seconds'))
        self.tick(at=101.0)
        self.assertEqual((self.part('Penalty')['alpha'], self.part('Percent')['alpha']), (0.3, 0.5))
        self.assertIn('>80%<', self.part('Percent')['text'])

    def test_repaired_gun_goes_back_to_green_100_percent(self):
        self.damage(1.25, gun='destroyed')
        self.tick([0.25, 0.25, 0.25, 0.25], at=100.1)
        self.assertIn('>80%<', self.part('Percent')['text'])
        self.damage(1.0)
        self.tick([0.2, 0.2, 0.2, 0.2], at=100.2)
        self.assertIn("color='#C7FE48'>100%<", self.part('Percent')['text'])
        self.assertFalse(self.visible('Penalty'))

    def test_injured_gunner_and_stun_count_but_a_damaged_engine_alone_does_not(self):
        sys.modules['BigWorld'].serverTime = lambda: 500.0
        self.damage(1.25, engine='critical')
        self.tick([0.25, 0.25, 0.25, 0.25], at=100.1)
        self.assertIn("color='#C7FE48'>100%<", self.part('Percent')['text'])
        self.player._PlayerAvatar__dispersionInfo[0] = 1.0
        self.player.deviceStates = {}
        self.tick([0.2, 0.2, 0.2, 0.2], at=100.2)
        self.damage(1.6, gunner1='destroyed')
        self.tick([0.32, 0.32, 0.32, 0.32], at=100.3)
        self.assertIn('>63%<', self.part('Percent')['text'])
        self.damage(1.6)
        self.player.vehicle = _Obj(stunInfo=510.0)
        self.tick(at=100.4)
        self.assertIn('>63%<', self.part('Percent')['text'])

    def test_aim_penalty_off_keeps_the_old_100_percent(self):
        self.mod._timer.settings['aimTimer']['penalty'] = False
        self.damage(1.25, gun='critical')
        self.tick([0.25, 0.25, 0.25, 0.25], at=100.1)
        self.assertIn("color='#C7FE48'>100%<", self.part('Percent')['text'])
        self.assertFalse(self.visible('Penalty'))

    def test_type_71_cooling_zone_and_tick_shrink_under_the_red_cap(self):
        type_71_gun = _Obj(shotDispersionAngle=0.24, tags=frozenset(['dualAccuracy']),
                           dualAccuracy=_Obj(afterShotDispersionAngle=0.4, coolingDelay=4.0))
        self.player._PlayerAvatar__getDetailedVehicleDescriptor = lambda: _Obj(gun=type_71_gun)
        self.tick([0.24, 0.24, 0.24, 0.4], at=90.0)
        self.damage(1.25, gun='critical')
        self.tick([0.5, 0.5, 0.5, 0.5], at=100.0)
        self.tick(at=101.0)
        self.assertEqual(self.part('Penalty')['height'], 13)
        self.assertEqual(self.part('Limit')['y'], int(round(32 - 51 * 0.6)))
        self.assertEqual(self.part('Locked')['height'], int(round(51 * 0.4)))
        self.assertEqual(self.part('Locked')['y'], int(round(32 - 51 + 51 * 0.4 / 2)))
        self.assertIn("color='#FF5247'>80%<", self.part('Percent')['text'])

    def test_a_small_penalty_keeps_its_whole_red_cap_above_a_full_fill(self):
        self.tick([0.2, 0.2, 0.2, 0.2], at=100.1)
        self.damage(1 / 0.98, gunner1='critical')
        self.tick([0.2 / 0.98] * 4, at=100.2)
        self.assertIn('>98%<', self.part('Percent')['text'])
        penalty, fill = self.part('Penalty'), self.part('Fill')
        self.assertEqual((penalty['height'], fill['height']), (3, 61))
        self.assertLessEqual(penalty['y'] + penalty['height'] / 2.0, fill['y'] - fill['height'] / 2.0)

    def test_stops_watching_shots_after_the_battle(self):
        self.events.onAvatarBecomeNonPlayer()
        self.assertEqual(self.ammo.onShellsUpdated.handlers, [])

    def test_driving_tank_is_not_shown_as_aimed(self):
        self.tick([0.8, 0.8, 0.8, 0.8])
        self.assertIn("color='#FCAF1A'>25%<", self.part('Percent')['text'])
        self.assertIn("color='#FCAF1A'>2.8 s<", self.part('Seconds')['text'])

    def test_dead_tank_hides_the_bar(self):
        self.player.isVehicleAlive = False
        self.tick()
        self.assertFalse(any(self.visible(name) for name in ('Track', 'Fill', 'Seconds', 'Percent')))

    def test_bar_follows_the_crosshair_and_saves_where_it_is_dragged(self):
        self.crosshair.move_to(1300, 700)
        self.assertEqual((self.part('Track')['x'], self.part('Track')['y']), (170, -20))
        self.drag(self.alias('Percent'), 200, 30)
        self.assertEqual(self.mod._timer.settings['aimTimer']['x'], 180)
        self.assertEqual(self.mod._timer.settings['aimTimer']['y'], 8)

    def test_each_view_keeps_its_own_position(self):
        self.drag(self.alias('Track'), 120, 0)
        self.crosshair.view_id = 2
        self.crosshair.onCrosshairViewChanged(2)
        self.assertNotIn('sniper', self.mod._timer.settings['aimTimer'])
        self.assertEqual((self.part('Track')['x'], self.part('Track')['y']), (120, 0))
        self.drag(self.alias('Track'), 300, 90)
        sniper = self.mod._timer.settings['aimTimer']['sniper']
        self.assertEqual((sniper['x'], sniper['y']), (300, 90))
        self.crosshair.view_id = 1
        self.crosshair.onCrosshairViewChanged(1)
        self.assertEqual((self.part('Track')['x'], self.part('Track')['y']), (120, 0))
        self.assertEqual(self.mod._timer.settings['aimTimer']['x'], 120)

    def test_former_default_view_positions_are_dropped_but_dragged_ones_kept(self):
        config = sys.modules['gui.mods.gunner_hud.config']
        settings = self.mod._timer.settings
        settings['aimTimer']['sniper'] = {'x': 120, 'y': 60}
        settings['aimTimer']['strategic'] = {'x': 200, 'y': 10}
        config.save(settings)
        loaded = config.load()
        self.assertNotIn('sniper', loaded['aimTimer'])
        self.assertEqual(loaded['aimTimer']['strategic'], {'x': 200, 'y': 10})

    def test_former_default_positions_move_to_the_new_ones_but_chosen_ones_stay(self):
        config = sys.modules['gui.mods.gunner_hud.config']
        settings = self.mod._timer.settings
        settings['x'], settings['y'] = 0, 60
        config.save(settings)
        loaded = config.load()
        self.assertEqual((loaded['x'], loaded['y']), (0, 80))
        settings['x'], settings['y'] = 5, 141
        config.save(settings)
        self.assertEqual((config.load()['x'], config.load()['y']), (5, 141))

    def test_alphabetical_creation_order_stacks_the_fill_above_the_track(self):
        aim_view = sys.modules['gui.mods.gunner_hud.aim_view']
        aliases = [alias for alias in self.guiflash.components if alias.startswith('maksforgeGunnerHudAim')]
        self.assertEqual(tuple(sorted(aliases)), aim_view.STACKING_ORDER)

    def test_turned_off_creates_no_bar(self):
        self.mod.fini()
        self.mod._timer.settings['aimTimer']['enabled'] = False
        sys.modules['gui.mods.gunner_hud.config'].save(self.mod._timer.settings)
        self.mod.init()
        self.assertFalse([alias for alias in self.guiflash.components if alias.startswith('maksforgeGunnerHudAim')])

    def test_switching_the_aim_timer_off_and_on_in_battle_starts_the_bar_afresh(self):
        self.tick([0.2, 0.2, 0.2, 0.2], at=100.1)
        self.tick(at=101.0)
        timer = self.mod._timer
        timer.settings['aimTimer']['enabled'] = False
        timer.apply_settings()
        timer.settings['aimTimer']['enabled'] = True
        timer.apply_settings()
        self.tick(at=102.0)
        self.assertEqual(self.part('Fill')['alpha'], 0.9)


LINKAGE = 'maksforge.gunner_hud'
CONFIG_PATH = os.path.join('mods', 'configs', 'gunner_hud', 'config.json')


class SettingsWindowTest(_StubbedGameTest):

    def setUp(self):
        super(SettingsWindowTest, self).setUp()
        self.api = _install_mods_settings_api()
        self.chat_ctrl = sys.modules['gui.battle_control.controllers.chat_cmd_ctrl'].ChatCommandsController

    def start_game(self, config=None):
        if config is not None:
            os.makedirs(os.path.dirname(CONFIG_PATH))
            with open(CONFIG_PATH, 'w') as f:
                json.dump(config, f)
        self.mod = importlib.import_module('gui.mods.mod_gunner_hud')
        self.mod.init()
        self.addCleanup(self.mod.fini)
        self.events.onAvatarReady()

    def restart_game(self):
        self.mod.fini()
        for name in [name for name in sys.modules if 'gunner_hud' in name]:
            del sys.modules[name]
        self.start_game()

    def change(self, **values):
        self.api.updateModSettings(LINKAGE, dict(self.api.settings[LINKAGE], **values))

    def label(self):
        return self.guiflash.components.get('maksforgeGunnerHud', {})

    def aim_parts(self):
        return [alias for alias in self.guiflash.components if alias.startswith('maksforgeGunnerHudAim')]

    def saved(self):
        with open(CONFIG_PATH) as f:
            return json.load(f)

    def press_reload(self):
        del self.chat_ctrl.sent[:]
        self.chat_ctrl().sendReloadingCommand()
        return self.chat_ctrl.sent

    def test_registers_the_page_with_the_config_values(self):
        self.start_game()
        template = self.api.templates[LINKAGE]
        self.assertEqual(template['modDisplayName'], 'Gunner HUD')
        controls = dict((c['varName'], c) for column in ('column1', 'column2') for c in template[column]
                        if 'varName' in c)
        self.assertEqual(sorted(controls), ['abilityCharge', 'aimPenalty', 'aimTimer', 'aresLine', 'autoreloaderLine', 'fontSize',
                                            'hideWhenFull', 'magazineLine', 'penetration', 'reloadChatLine', 'spareHe'])
        self.assertEqual((controls['fontSize']['minimum'], controls['fontSize']['maximum']), (10, 24))
        self.assertEqual(self.api.settings[LINKAGE], {
            'enabled': True, 'aimTimer': True, 'aimPenalty': True, 'abilityCharge': True, 'autoreloaderLine': True, 'magazineLine': True,
            'aresLine': True, 'reloadChatLine': True, 'hideWhenFull': False, 'fontSize': 14, 'penetration': True,
            'spareHe': True})

    def test_penetration_switch_is_saved_under_its_own_key(self):
        self.start_game()
        self.change(penetration=False)
        self.assertFalse(self.mod._timer.settings['penetration']['enabled'])
        self.assertFalse(self.saved()['penetration']['enabled'])

    def test_spare_he_switch_is_saved_under_the_penetration_estimate(self):
        self.start_game()
        self.change(spareHe=False)
        self.assertFalse(self.mod._timer.settings['penetration']['spareHe'])
        self.assertFalse(self.saved()['penetration']['spareHe'])

    def test_ability_charge_switch_is_saved_under_its_own_key(self):
        self.start_game()
        self.change(abilityCharge=False)
        self.assertFalse(self.mod._timer.settings['abilityCharge']['enabled'])
        self.assertFalse(self.saved()['abilityCharge']['enabled'])

    def test_aim_penalty_switch_is_saved_under_the_aim_timer(self):
        self.start_game()
        self.change(aimPenalty=False)
        self.assertFalse(self.mod._timer.settings['aimTimer']['penalty'])
        self.assertFalse(self.saved()['aimTimer']['penalty'])

    def test_a_change_on_the_page_applies_at_once_and_is_saved_to_config_json(self):
        self.start_game()
        self.assertTrue(self.aim_parts())
        self.change(fontSize=18.0, aimTimer=False, hideWhenFull=True)
        settings = self.mod._timer.settings
        self.assertEqual((settings['fontSize'], settings['aimTimer']['enabled'], settings['hideWhenFull']),
                         (18, False, True))
        self.assertFalse(self.aim_parts())
        self.callbacks[-1]()
        self.assertIn("size='18'", self.label()['text'])

        saved = self.saved()
        self.assertEqual((saved['fontSize'], saved['aimTimer']['enabled'], saved['hideWhenFull']), (18, False, True))
        self.assertEqual((saved['x'], saved['y'], saved['aimTimer']['x']), (0, 80, 150))

        self.change(aimTimer=True)
        self.assertTrue(self.aim_parts())

    def test_autoreloader_line_off_hides_the_shell_times(self):
        self.start_game()
        self.assertTrue(self.label()['visible'])
        self.change(autoreloaderLine=False)
        self.callbacks[-1]()
        self.assertFalse(self.label()['visible'])
        self.assertFalse(self.saved()['autoreloaderLine'])
        self.change(autoreloaderLine=True)
        self.callbacks[-1]()
        self.assertTrue(self.label()['visible'])

    def test_config_json_wins_over_values_the_page_kept(self):
        self.start_game()
        self.api.settings[LINKAGE]['fontSize'] = 20
        self.restart_game()
        self.assertEqual(self.api.settings[LINKAGE]['fontSize'], 14)
        self.assertEqual(self.mod._timer.settings['fontSize'], 14)

    def test_a_hand_edited_config_json_shows_on_the_page(self):
        self.start_game({'fontSize': 30, 'reloadChatLine': False})
        self.assertEqual(self.api.settings[LINKAGE]['fontSize'], 24)
        self.assertFalse(self.api.settings[LINKAGE]['reloadChatLine'])
        self.assertEqual(self.mod._timer.settings['fontSize'], 30)

    def test_changing_another_control_keeps_a_hand_set_font_size(self):
        self.start_game({'fontSize': 30})
        self.change(hideWhenFull=True)
        saved = self.saved()
        self.assertEqual((saved['fontSize'], saved['hideWhenFull']), (30, True))
        self.assertEqual(self.mod._timer.settings['fontSize'], 30)

    def test_turning_the_mod_off_and_on_from_the_page(self):
        self.start_game()
        self.change(enabled=False)
        self.assertEqual(self.guiflash.components, {})
        self.assertEqual((self.events.onAvatarReady.handlers, self.events.onAvatarBecomeNonPlayer.handlers), ([], []))
        self.assertEqual(self.press_reload(), ['game reload command'])
        self.assertFalse(self.saved()['enabled'])

        self.change(enabled=True)
        self.events.onAvatarReady()
        self.assertTrue(self.label()['visible'])
        self.assertTrue(self.aim_parts())
        self.assertEqual(self.press_reload(), [('Magazine 1/3, full in 15 s', 0)])

    def test_reload_line_follows_the_page_without_a_restart(self):
        self.start_game({'reloadChatLine': False})
        self.assertEqual(self.press_reload(), ['game reload command'])
        self.change(reloadChatLine=True)
        self.assertEqual(self.press_reload(), [('Magazine 1/3, full in 15 s', 0)])
        self.change(reloadChatLine=False)
        self.assertEqual(self.press_reload(), ['game reload command'])


if __name__ == '__main__':
    unittest.main()
