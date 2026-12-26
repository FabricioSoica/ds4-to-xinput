#!/usr/bin/env python3
"""
ds4-to-xinput: use a PlayStation (or any SDL-supported) controller as a
virtual Xbox 360 controller.

Reads the physical controller through SDL (pygame / pygame-ce) and mirrors it
to a virtual Xbox 360 pad created with vgamepad (ViGEmBus on Windows,
uinput on Linux). Rumble from the game is forwarded back to the controller.
On Windows, if HidHide is installed, the physical controller is hidden from
games while this runs, so they only see the Xbox pad (see hidhide.py).

Usage:
    python ds4_to_xinput.py              # auto-detect the controller
    python ds4_to_xinput.py --list       # list detected controllers
    python ds4_to_xinput.py --device 1   # pick by index (or part of the name)
    python ds4_to_xinput.py --led purple --map mute=guide --save-config
    python ds4_to_xinput.py --help
"""

import argparse
import configparser
import ctypes
import os
import platform
import sys
import threading
import time
import traceback

__version__ = "1.3.0"

# Must be set before pygame is imported.
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")  # keep reading while the game has focus
os.environ.setdefault("SDL_JOYSTICK_HIDAPI_PS4_RUMBLE", "1")        # rumble on DS4 over Bluetooth
os.environ.setdefault("SDL_JOYSTICK_HIDAPI_PS5_RUMBLE", "1")        # rumble on DualSense over Bluetooth
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

try:
    import pygame
    from pygame._sdl2 import controller as sdl_ctrl
except ImportError:
    sys.exit("pygame is missing. Install it with:  pip install pygame-ce")

import drivers
import hidhide


FROZEN = getattr(sys, "frozen", False)  # running as the packaged .exe
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
DEFAULT_CONFIG = os.path.join(APP_DIR, "ds4-to-xinput.ini")

VIGEMBUS_URL = "https://github.com/nefarius/ViGEmBus/releases"
HIDHIDE_URL = "https://github.com/nefarius/HidHide/releases"

# Physical devices whose name contains any of these are skipped, so the
# virtual Xbox pad we create is never picked up as the input.
XBOX_NAME_HINTS = ("xbox", "x-box", "xinput", "x360")

LED_REFRESH = 1.0  # seconds between light bar updates, see refresh_light_bar()

# PlayStation button name -> SDL button.
SOURCE_BUTTONS = {
    "cross": pygame.CONTROLLER_BUTTON_A,
    "circle": pygame.CONTROLLER_BUTTON_B,
    "square": pygame.CONTROLLER_BUTTON_X,
    "triangle": pygame.CONTROLLER_BUTTON_Y,
    "l1": pygame.CONTROLLER_BUTTON_LEFTSHOULDER,
    "r1": pygame.CONTROLLER_BUTTON_RIGHTSHOULDER,
    "l3": pygame.CONTROLLER_BUTTON_LEFTSTICK,
    "r3": pygame.CONTROLLER_BUTTON_RIGHTSTICK,
    "share": pygame.CONTROLLER_BUTTON_BACK,  # "Create" on the DualSense
    "options": pygame.CONTROLLER_BUTTON_START,
    "ps": pygame.CONTROLLER_BUTTON_GUIDE,
    "up": pygame.CONTROLLER_BUTTON_DPAD_UP,
    "down": pygame.CONTROLLER_BUTTON_DPAD_DOWN,
    "left": pygame.CONTROLLER_BUTTON_DPAD_LEFT,
    "right": pygame.CONTROLLER_BUTTON_DPAD_RIGHT,
}
# Not exported by pygame, and missing on some controllers.
EXTRA_BUTTONS = {
    "mute": 15,      # SDL_CONTROLLER_BUTTON_MISC1, the DualSense microphone button
    "touchpad": 20,  # SDL_CONTROLLER_BUTTON_TOUCHPAD
}
SOURCE_TRIGGERS = {
    "l2": pygame.CONTROLLER_AXIS_TRIGGERLEFT,
    "r2": pygame.CONTROLLER_AXIS_TRIGGERRIGHT,
}
SOURCES = list(SOURCE_BUTTONS) + list(EXTRA_BUTTONS) + list(SOURCE_TRIGGERS)

# Xbox button name -> XInput button bit.
TARGET_BUTTONS = {
    "a": 0x1000, "b": 0x2000, "x": 0x4000, "y": 0x8000,
    "lb": 0x0100, "rb": 0x0200, "ls": 0x0040, "rs": 0x0080,
    "back": 0x0020, "start": 0x0010, "guide": 0x0400,
    "up": 0x0001, "down": 0x0002, "left": 0x0004, "right": 0x0008,
}
TARGETS = list(TARGET_BUTTONS) + ["lt", "rt", "none"]

DEFAULT_MAPPING = {
    "cross": "a", "circle": "b", "square": "x", "triangle": "y",
    "l1": "lb", "r1": "rb", "l2": "lt", "r2": "rt", "l3": "ls", "r3": "rs",
    "share": "back", "touchpad": "back", "options": "start", "ps": "guide", "mute": "none",
    "up": "up", "down": "down", "left": "left", "right": "right",
}

AXIS_MAX = 32767.0


class StartupError(Exception):
    """A problem the user can fix; shown as a plain message, without a traceback."""


# --------------------------------------------------------------------------
# Virtual Xbox pad
# --------------------------------------------------------------------------

def driver_error(exc):
    """Turn a vgamepad failure into instructions."""
    if sys.platform == "win32":
        if "BUS_NOT_FOUND" in str(exc):
            problem = "The ViGEmBus driver is not installed (or is disabled)."
        elif "VERSION_MISMATCH" in str(exc):
            problem = "The installed ViGEmBus driver is the wrong version."
        else:
            problem = "The ViGEmBus driver could not create the virtual controller."
        steps = ("It is what makes the virtual Xbox controller possible. To fix it:\n"
                 "  1. Download and run the installer: %s\n"
                 "  2. Restart the PC\n"
                 "  3. Start ds4-to-xinput again" % VIGEMBUS_URL)
    elif sys.platform.startswith("linux"):
        problem = "Could not create a virtual controller through uinput."
        steps = ("Your user needs write access to /dev/uinput:\n"
                 "https://github.com/FabricioSoica/ds4-to-xinput#install-from-source")
    else:
        problem = "Virtual controllers are only supported on Windows and Linux."
        steps = ""
    return StartupError("%s\n%s\n\nDetails: %s" % (problem, steps, exc))


def load_vgamepad():
    """Import vgamepad, which connects to the driver as soon as it is imported."""
    try:
        import vgamepad
    except ModuleNotFoundError as exc:
        raise StartupError("%s is missing. Install it with:  pip install vgamepad" % exc.name)
    except Exception as exc:
        raise driver_error(exc)
    return vgamepad


def create_pad(vg):
    try:
        return vg.VX360Gamepad()
    except Exception as exc:
        raise driver_error(exc)


# --------------------------------------------------------------------------
# SDL helpers (tolerant of differences between pygame and pygame-ce)
# --------------------------------------------------------------------------

def device_name(index):
    name_forindex = getattr(sdl_ctrl, "name_forindex", None)
    if name_forindex is not None:
        try:
            return name_forindex(index) or ""
        except Exception:
            pass
    try:
        return pygame.joystick.Joystick(index).get_name() or ""
    except Exception:
        return ""


def is_game_controller(index):
    is_controller = getattr(sdl_ctrl, "is_controller", None)
    if is_controller is None:
        return True
    try:
        return bool(is_controller(index))
    except Exception:
        return False


def is_attached(ctrl):
    try:
        return bool(ctrl.attached())
    except AttributeError:
        return True
    except Exception:
        return False


def list_devices():
    """Return [(index, name, usable)] for every device SDL sees."""
    devices = []
    for i in range(sdl_ctrl.get_count()):
        name = device_name(i) or "device %d" % i
        usable = is_game_controller(i) and not any(h in name.lower() for h in XBOX_NAME_HINTS)
        devices.append((i, name, usable))
    return devices


def open_controller(selector=None):
    """Open the first usable controller, or the one matching `selector`
    (an index or a case-insensitive part of the name)."""
    for index, name, usable in list_devices():
        if selector is None:
            if not usable:
                continue
        elif selector.isdigit():
            if index != int(selector):
                continue
        elif selector.lower() not in name.lower():
            continue
        try:
            return sdl_ctrl.Controller(index), name, index
        except Exception:
            continue
    return None, None, None


def usb_ids(index):
    """(vendor_id, product_id) of SDL device `index`, or (None, None)."""
    try:
        guid = pygame.joystick.Joystick(index).get_guid()
    except Exception:
        return None, None
    return hidhide.ids_from_sdl_guid(guid)


def init_sdl():
    try:
        pygame.display.init()  # needed for the event pump; no window is opened
    except pygame.error:
        os.environ["SDL_VIDEODRIVER"] = "dummy"  # headless Linux
        pygame.display.init()
    pygame.joystick.init()
    sdl_ctrl.init()


# --------------------------------------------------------------------------
# Conversion
# --------------------------------------------------------------------------

def stick(raw, deadzone):
    """SDL axis (-32768..32767) -> -1.0..1.0, with a per-axis deadzone rescaled
    so movement starts smoothly right after it."""
    value = max(-1.0, min(1.0, raw / AXIS_MAX))
    magnitude = abs(value)
    if magnitude < deadzone:
        return 0.0
    scaled = (magnitude - deadzone) / (1.0 - deadzone)
    return scaled if value > 0 else -scaled


def trigger(raw, digital_threshold=None):
    """SDL trigger (0..32767) -> 0..255.
    With a digital threshold (0..1) the trigger is either fully released or fully pressed."""
    if digital_threshold is not None:
        return 255 if raw / AXIS_MAX > digital_threshold else 0
    return max(0, min(255, int(raw * 255 / AXIS_MAX)))


def set_light_bar(ctrl, index, color):
    """Set the controller's light bar to an (r, g, b) color. Returns True on success."""
    for get_target in (lambda: ctrl, lambda: pygame.joystick.Joystick(index)):
        try:
            if get_target().set_led(color) is not False:
                return True
        except Exception:
            continue
    return False


def refresh_light_bar(ctrl, index, color):
    """Send the color again, in case another program (usually Steam) replaced it.
    SDL drops repeats of the same color for 5 s, so a nearly identical one goes first."""
    red, green, blue = color
    set_light_bar(ctrl, index, (red, green, blue ^ 1))
    set_light_bar(ctrl, index, color)


# --------------------------------------------------------------------------
# Rumble (game -> virtual pad -> physical controller)
# --------------------------------------------------------------------------

class Rumble:
    REFRESH = 1.0  # seconds between re-sending an ongoing rumble

    def __init__(self):
        self._lock = threading.Lock()
        self._large = 0
        self._small = 0
        self._dirty = False
        self._last_sent = 0.0

    # Called by vgamepad from its own thread; signature is fixed by vgamepad.
    def callback(self, client, target, large_motor, small_motor, led_number, user_data):
        with self._lock:
            self._large, self._small, self._dirty = large_motor, small_motor, True

    def apply(self, ctrl):
        now = time.monotonic()
        with self._lock:
            large, small, dirty = self._large, self._small, self._dirty
            self._dirty = False
        active = large or small
        if not dirty and not (active and now - self._last_sent > self.REFRESH):
            return
        self._last_sent = now
        try:
            if active:
                ctrl.rumble(large / 255.0, small / 255.0, int(self.REFRESH * 2000))
            else:
                ctrl.stop_rumble()
        except Exception:
            pass  # controller without rumble support


# --------------------------------------------------------------------------
# Main loop
# --------------------------------------------------------------------------

def read_button(ctrl, name):
    if name in SOURCE_BUTTONS:
        return ctrl.get_button(SOURCE_BUTTONS[name])
    try:
        return ctrl.get_button(EXTRA_BUTTONS[name])
    except Exception:
        return False  # this controller or pygame version doesn't have it


def mirror(ctrl, pad, args):
    """Copy the state of the physical controller to the virtual pad."""
    deadzone = args.deadzone
    pressed = 0
    triggers = {"lt": 0, "rt": 0}
    for source, target in args.mapping.items():
        if target == "none":
            continue
        if source in SOURCE_TRIGGERS:
            value = trigger(ctrl.get_axis(SOURCE_TRIGGERS[source]), args.digital_triggers)
        else:
            value = 255 if read_button(ctrl, source) else 0
        if target in triggers:
            triggers[target] = max(triggers[target], value)
        elif value > 127:  # a trigger mapped to a button fires at half travel
            pressed |= TARGET_BUTTONS[target]
    for bit in TARGET_BUTTONS.values():
        if pressed & bit:
            pad.press_button(button=bit)
        else:
            pad.release_button(button=bit)

    # SDL's Y axis points down, XInput's points up.
    pad.left_joystick_float(
        x_value_float=stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_LEFTX), deadzone),
        y_value_float=-stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_LEFTY), deadzone),
    )
    pad.right_joystick_float(
        x_value_float=stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_RIGHTX), deadzone),
        y_value_float=-stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_RIGHTY), deadzone),
    )
    pad.left_trigger(value=triggers["lt"])
    pad.right_trigger(value=triggers["rt"])
    pad.update()


def start_hidhide(args):
    """Start a HidHide session so games only see the virtual pad.
    Returns the session, or None when hiding is off or unavailable."""
    if sys.platform != "win32" or args.no_hide:
        return None
    cli = hidhide.find_cli()
    if cli is None:
        print("Tip: games may read BOTH controllers (double input, camera spinning on L2/R2).\n"
              "     Install HidHide and reboot so they see only the Xbox controller:\n"
              "     https://github.com/nefarius/HidHide\n"
              "     Download: %s" % HIDHIDE_URL)
        return None
    session = hidhide.HidHideSession(cli)
    try:
        session.start()
        return session
    except hidhide.HidHideError as exc:
        if exc.needs_admin and not hidhide.is_admin() and not args.elevated:
            print("HidHide needs administrator rights, asking for permission...")
            if hidhide.relaunch_as_admin(["--elevated"]):
                sys.exit(0)  # the elevated copy takes over in a new window
            print("Permission denied; running without hiding the controller.")
        else:
            print("HidHide unavailable (%s); running without hiding the controller." % exc)
        return None


def hide_controller(session, index, name):
    vendor, product = usb_ids(index)
    if vendor is None:
        print("HidHide: could not identify %s, it stays visible to games." % name)
        return
    try:
        hidden = session.hide(vendor, product)
    except hidhide.HidHideError as exc:
        print("HidHide: could not hide the controller: %s" % exc)
        return
    if hidden:
        print("Hidden from games: %s (restart the game if it was already open)." % name)


def run(args):
    vg = load_vgamepad()
    session = start_hidhide(args)
    try:
        init_sdl()
        translate(args, create_pad(vg), session)
    finally:
        if session is not None:
            session.restore()
            print("Controller visible to games again.")
        pygame.quit()


def translate(args, pad, session):
    """Mirror the controller until Ctrl+C."""
    rumble = Rumble()
    if not args.no_rumble:
        try:
            pad.register_notification(callback_function=rumble.callback)
        except Exception as exc:
            print("Rumble disabled: %s" % exc)
            args.no_rumble = True
    print("Virtual Xbox 360 controller created. Press Ctrl+C to quit.")
    if args.config_used:
        print("Settings loaded from %s" % args.config_used)
    if args.digital_triggers is not None:
        print("Digital triggers: any press above %d%% counts as fully pressed." % round(args.digital_triggers * 100))
    remapped = ["%s -> %s" % item for item in args.mapping.items() if DEFAULT_MAPPING[item[0]] != item[1]]
    if remapped:
        print("Remapped: %s" % ", ".join(remapped))

    ctrl = None
    last_hint = 0.0
    keep_led, next_led = False, 0.0
    period = 1.0 / args.rate

    try:
        while True:
            pygame.event.pump()

            if ctrl is None or not is_attached(ctrl):
                if ctrl is not None:
                    print("Controller disconnected, waiting...")
                    pad.reset()
                    pad.update()
                ctrl, name, index = open_controller(args.device)
                if ctrl is None:
                    if time.monotonic() - last_hint > 5:
                        seen = ", ".join(n for _, n, _ in list_devices()) or "none"
                        print("Waiting for a controller... (seen: %s)" % seen)
                        last_hint = time.monotonic()
                    time.sleep(0.5)
                    continue
                print("Connected: %s" % name)
                if args.led is not None:
                    keep_led = set_light_bar(ctrl, index, args.led)
                    next_led = time.monotonic() + LED_REFRESH
                    if not keep_led:
                        print("This controller's light bar can't be changed.")
                if session is not None:
                    hide_controller(session, index, name)

            mirror(ctrl, pad, args)
            if keep_led and time.monotonic() >= next_led:
                refresh_light_bar(ctrl, index, args.led)
                next_led = time.monotonic() + LED_REFRESH
            if not args.no_rumble:
                rumble.apply(ctrl)
            time.sleep(period)
    except KeyboardInterrupt:
        print("\nBye.")
    finally:
        try:
            pad.reset()
            pad.update()
            if ctrl is not None:
                ctrl.stop_rumble()
        except Exception:
            pass


# --------------------------------------------------------------------------
# Options and config file
# --------------------------------------------------------------------------

def light_bar_color(value):
    """argparse type: 'off', a color name ('red') or hex ('#ff8800') -> (r, g, b)."""
    if value.lower() == "off":
        return (0, 0, 0)
    try:
        color = pygame.Color(value if not _is_bare_hex(value) else "#" + value)
    except ValueError:
        raise argparse.ArgumentTypeError("unknown color %r (try red, blue, #ff8800 or off)" % value)
    return (color.r, color.g, color.b)


def _is_bare_hex(value):
    return len(value) == 6 and all(c in "0123456789abcdefABCDEF" for c in value)


def number(low, high, kind=float):
    """argparse type: a number between low and high."""
    def parse(value):
        try:
            result = kind(value)
        except ValueError:
            result = None
        if result is None or not low <= result <= high:
            raise argparse.ArgumentTypeError("%r is not a number from %s to %s" % (value, low, high))
        return result
    return parse


def button_remap(value):
    """argparse type: 'touchpad=start' -> ('touchpad', 'start')."""
    source, _, target = (part.strip().lower() for part in value.partition("="))
    if source not in SOURCES:
        raise argparse.ArgumentTypeError(
            "unknown PlayStation button %r (use one of: %s)" % (source, ", ".join(SOURCES)))
    if target not in TARGETS:
        raise argparse.ArgumentTypeError(
            "unknown Xbox button %r (use one of: %s)" % (target, ", ".join(TARGETS)))
    return source, target


# Config keys are the option names without the dashes.
CONFIG_VALUES = ("device", "deadzone", "rate", "led", "digital-triggers")
CONFIG_SWITCHES = ("no-rumble", "no-hide", "digital-triggers")  # accept yes / no
YES, NO = ("yes", "true", "on"), ("no", "false", "off")


def config_to_argv(path):
    """Read an .ini file and return the equivalent command-line options."""
    ini = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    try:
        with open(path, encoding="utf-8-sig") as f:  # -sig: Notepad may add a BOM
            ini.read_file(f)
    except (OSError, UnicodeDecodeError, configparser.Error) as exc:
        raise StartupError("Could not read the config file %s\n%s" % (path, exc))

    def bad(message):
        return StartupError("Problem in the config file %s\n%s" % (path, message))

    argv = []
    for section in ini.sections():
        if section not in ("options", "buttons"):
            raise bad("Unknown section [%s] (use [options] and [buttons])." % section)
    for key, value in (ini.items("options") if ini.has_section("options") else ()):
        if key in CONFIG_SWITCHES and value.lower() in YES:
            argv.append("--" + key)
        elif key in CONFIG_SWITCHES and value.lower() in NO:
            continue
        elif key in CONFIG_VALUES:
            argv.append("--%s=%s" % (key, value))
        elif key in CONFIG_SWITCHES:
            raise bad("%s must be yes or no, not %r." % (key, value))
        else:
            raise bad("Unknown option %r." % key)
    for source, target in (ini.items("buttons") if ini.has_section("buttons") else ()):
        argv.append("--map=%s=%s" % (source, target))
    return argv


def save_config(args, path):
    """Write the options in effect to an .ini file."""
    ini = configparser.ConfigParser(interpolation=None)
    ini["options"] = {"deadzone": "%g" % args.deadzone, "rate": str(args.rate)}
    if args.device is not None:
        ini["options"]["device"] = args.device
    if args.led is not None:
        ini["options"]["led"] = "#%02x%02x%02x" % args.led if any(args.led) else "off"
    if args.digital_triggers is not None:
        ini["options"]["digital-triggers"] = "%g" % args.digital_triggers
    for key in ("no-rumble", "no-hide"):
        if getattr(args, key.replace("-", "_")):
            ini["options"][key] = "yes"
    ini["buttons"] = {s: t for s, t in args.mapping.items() if DEFAULT_MAPPING[s] != t}
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("# ds4-to-xinput settings. Keys are the command-line options without the dashes;\n"
                    "# [buttons] holds PlayStation button = Xbox button.\n\n")
            ini.write(f)
    except OSError as exc:
        raise StartupError("Could not save the config file: %s" % exc)


def build_parser():
    p = argparse.ArgumentParser(
        prog="ds4-to-xinput" if FROZEN else "ds4_to_xinput",
        description="Use a PlayStation (or other SDL-supported) controller as a virtual Xbox 360 controller.",
    )
    p.add_argument("--list", action="store_true", help="list detected controllers and exit")
    p.add_argument("--device", metavar="INDEX|NAME",
                   help="controller to use: index from --list or part of its name (default: first non-Xbox controller)")
    p.add_argument("--deadzone", type=number(0, 0.9), default=0.08, metavar="0-0.9",
                   help="analog stick deadzone (default: 0.08)")
    p.add_argument("--rate", type=number(1, 1000, int), default=250, metavar="HZ",
                   help="updates per second, 1-1000 (default: 250)")
    p.add_argument("--no-rumble", action="store_true", help="do not forward vibration")
    p.add_argument("--led", type=light_bar_color, metavar="COLOR",
                   help="light bar color: a name (red, purple...), hex (#ff8800) or 'off' (default: unchanged)")
    p.add_argument("--digital-triggers", type=number(0, 0.95), nargs="?", const=0.05, metavar="THRESHOLD",
                   help="make L2/R2 on/off: any press above THRESHOLD (0-0.95, default 0.05) counts as fully pressed")
    p.add_argument("--map", type=button_remap, action="append", default=[], metavar="PS=XBOX",
                   help="remap a button, e.g. touchpad=start or mute=guide; repeat for more. "
                        "PS: %s. XBOX: %s" % (", ".join(SOURCES), ", ".join(TARGETS)))
    p.add_argument("--no-hide", action="store_true",
                   help="Windows: do not hide the physical controller from games with HidHide")
    p.add_argument("--config", metavar="FILE",
                   help="settings file to use (default: ds4-to-xinput.ini next to the program, if it exists)")
    p.add_argument("--no-config", action="store_true", help="ignore the settings file")
    p.add_argument("--save-config", action="store_true",
                   help="save the current options to the settings file and exit")
    p.add_argument("--install-drivers", action="store_true",
                   help="Windows .exe: install the missing drivers and exit")
    p.add_argument("--licenses", action="store_true", help="show third-party licenses and exit")
    p.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)  # set by the UAC relaunch
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    return p


def parse_args(argv=None):
    """Parse the command line on top of the config file (the command line wins)."""
    argv = sys.argv[1:] if argv is None else list(argv)
    p = build_parser()
    args = p.parse_args(argv)
    path = args.config or DEFAULT_CONFIG
    config_used = None
    if not args.no_config and (os.path.isfile(path) or (args.config and not args.save_config)):
        config_argv = config_to_argv(path)
        config_used = path
        try:
            p.parse_args(config_argv)
        except SystemExit:
            raise StartupError("Fix that option in the config file %s" % path)
        args = p.parse_args(config_argv + argv)

    args.config_path, args.config_used = path, config_used
    args.mapping = dict(DEFAULT_MAPPING)
    args.mapping.update(args.map)
    return args


def print_devices():
    """--list: versions (handy for bug reports) and every controller SDL sees."""
    flavor = "pygame-ce" if getattr(pygame, "IS_CE", False) else "pygame"
    print("ds4-to-xinput %s%s | Python %s | %s %s | SDL %s | %s" % (
        __version__, " (exe)" if FROZEN else "", platform.python_version(), flavor, pygame.version.ver,
        ".".join(map(str, pygame.get_sdl_version())), platform.platform()))
    init_sdl()
    time.sleep(0.5)  # give SDL a moment to enumerate devices
    pygame.event.pump()
    devices = list_devices()
    if not devices:
        print("No controllers detected.")
    for index, name, usable in devices:
        vendor, product = usb_ids(index)
        ids = " [%04x:%04x]" % (vendor, product) if vendor is not None else ""
        print("[%d] %s%s%s" % (index, name, ids, "" if usable else "  (skipped by default)"))
    pygame.quit()


def print_licenses():
    folder = getattr(sys, "_MEIPASS", APP_DIR)
    with open(os.path.join(folder, "THIRD_PARTY_LICENSES.txt"), encoding="utf-8") as f:
        print(f.read())


def install_drivers(args):
    """--install-drivers: ask for administrator rights if needed, then install."""
    if not FROZEN or sys.platform != "win32":
        raise StartupError("--install-drivers is only available in the Windows .exe.\n"
                           "ViGEmBus: %s\nHidHide:  %s" % (VIGEMBUS_URL, HIDHIDE_URL))
    todo = drivers.missing()
    if todo and not hidhide.is_admin():
        if args.elevated or not hidhide.relaunch_as_admin(["--elevated"]):
            raise StartupError("Administrator rights are needed to install the drivers.")
        print("Setup continues in the new window.")
        return
    if not drivers.install(todo):
        raise StartupError("Not everything was installed.")
    pause_before_closing()


def main(argv=None):
    args = parse_args(argv)
    if args.save_config:
        save_config(args, args.config_path)
        print("Settings saved to %s" % args.config_path)
        if args.config_path == DEFAULT_CONFIG:
            print("They will be used automatically from now on.")
    elif args.list:
        print_devices()
    elif args.licenses:
        print_licenses()
    elif args.install_drivers:
        install_drivers(args)
    elif drivers.offer_setup(want_hidhide=not args.no_hide):
        pause_before_closing()
    else:
        run(args)


def window_closes_on_exit():
    """True when nobody else keeps this console open: the elevated copy, or a
    double-clicked .exe (whose console holds only its launcher and itself)."""
    if "--elevated" in sys.argv:
        return True
    if not FROZEN or sys.platform != "win32":
        return False
    try:
        return ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_uint * 8)(), 8) <= 2
    except Exception:
        return False


def pause_before_closing():
    if window_closes_on_exit():
        try:
            input("\nPress Enter to close this window...")
        except (EOFError, KeyboardInterrupt):
            pass


def cli():
    """Entry point: run main() and keep error messages on screen."""
    code = 0
    try:
        main()
    except StartupError as exc:
        print("\n%s" % exc)
        code = 1
    except SystemExit as exc:  # argparse
        code = exc.code
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc()
        print("\nUnexpected error. Please report it: https://github.com/FabricioSoica/ds4-to-xinput/issues")
        code = 1
    if code:
        pause_before_closing()
    sys.exit(code)


if __name__ == "__main__":
    cli()
