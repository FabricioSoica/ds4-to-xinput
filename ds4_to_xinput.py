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
    python ds4_to_xinput.py --help
"""

import argparse
import os
import sys
import threading
import time

__version__ = "1.1.0"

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

try:
    import vgamepad as vg
except Exception as exc:  # ImportError, or the driver/DLL failing to load
    hint = {
        "win32": "Install the ViGEmBus driver: https://github.com/nefarius/ViGEmBus/releases",
        "linux": "Make sure /dev/uinput is writable (see README).",
    }.get(sys.platform, "vgamepad only supports Windows and Linux.")
    sys.exit("Could not load vgamepad (%s).\npip install vgamepad\n%s" % (exc, hint))

import hidhide


# Physical devices whose name contains any of these are skipped, so the
# virtual Xbox pad we create is never picked up as the input.
XBOX_NAME_HINTS = ("xbox", "x-box", "xinput", "x360")

# SDL_CONTROLLER_BUTTON_TOUCHPAD (pygame does not export it).
BUTTON_TOUCHPAD = getattr(pygame, "CONTROLLER_BUTTON_TOUCHPAD", 20)

X = vg.XUSB_BUTTON
BUTTON_MAP = {
    pygame.CONTROLLER_BUTTON_A: X.XUSB_GAMEPAD_A,                        # Cross
    pygame.CONTROLLER_BUTTON_B: X.XUSB_GAMEPAD_B,                        # Circle
    pygame.CONTROLLER_BUTTON_X: X.XUSB_GAMEPAD_X,                        # Square
    pygame.CONTROLLER_BUTTON_Y: X.XUSB_GAMEPAD_Y,                        # Triangle
    pygame.CONTROLLER_BUTTON_LEFTSHOULDER: X.XUSB_GAMEPAD_LEFT_SHOULDER,   # L1
    pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: X.XUSB_GAMEPAD_RIGHT_SHOULDER,  # R1
    pygame.CONTROLLER_BUTTON_LEFTSTICK: X.XUSB_GAMEPAD_LEFT_THUMB,         # L3
    pygame.CONTROLLER_BUTTON_RIGHTSTICK: X.XUSB_GAMEPAD_RIGHT_THUMB,       # R3
    pygame.CONTROLLER_BUTTON_BACK: X.XUSB_GAMEPAD_BACK,                  # Share / Create
    pygame.CONTROLLER_BUTTON_START: X.XUSB_GAMEPAD_START,                # Options
    pygame.CONTROLLER_BUTTON_GUIDE: X.XUSB_GAMEPAD_GUIDE,                # PS
    pygame.CONTROLLER_BUTTON_DPAD_UP: X.XUSB_GAMEPAD_DPAD_UP,
    pygame.CONTROLLER_BUTTON_DPAD_DOWN: X.XUSB_GAMEPAD_DPAD_DOWN,
    pygame.CONTROLLER_BUTTON_DPAD_LEFT: X.XUSB_GAMEPAD_DPAD_LEFT,
    pygame.CONTROLLER_BUTTON_DPAD_RIGHT: X.XUSB_GAMEPAD_DPAD_RIGHT,
}

AXIS_MAX = 32767.0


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

def mirror(ctrl, pad, args):
    deadzone, digital = args.deadzone, args.digital_triggers
    for src, dst in BUTTON_MAP.items():
        if ctrl.get_button(src):
            pad.press_button(button=dst)
        else:
            pad.release_button(button=dst)
    try:
        if ctrl.get_button(BUTTON_TOUCHPAD):  # touchpad click -> Back
            pad.press_button(button=X.XUSB_GAMEPAD_BACK)
    except Exception:
        pass

    # SDL's Y axis points down, XInput's points up.
    pad.left_joystick_float(
        x_value_float=stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_LEFTX), deadzone),
        y_value_float=-stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_LEFTY), deadzone),
    )
    pad.right_joystick_float(
        x_value_float=stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_RIGHTX), deadzone),
        y_value_float=-stick(ctrl.get_axis(pygame.CONTROLLER_AXIS_RIGHTY), deadzone),
    )
    pad.left_trigger(value=trigger(ctrl.get_axis(pygame.CONTROLLER_AXIS_TRIGGERLEFT), digital))
    pad.right_trigger(value=trigger(ctrl.get_axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT), digital))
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
              "     Download: https://github.com/nefarius/HidHide/releases")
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
    session = start_hidhide(args)
    init_sdl()

    pad = vg.VX360Gamepad()
    rumble = Rumble()
    if not args.no_rumble:
        try:
            pad.register_notification(callback_function=rumble.callback)
        except Exception as exc:
            print("Rumble disabled: %s" % exc)
            args.no_rumble = True
    print("Virtual Xbox 360 controller created. Press Ctrl+C to quit.")
    if args.digital_triggers is not None:
        print("Digital triggers: any press above %d%% counts as fully pressed." % round(args.digital_triggers * 100))

    ctrl = None
    last_hint = 0.0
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
                if args.led is not None and not set_light_bar(ctrl, index, args.led):
                    print("This controller's light bar can't be changed.")
                if session is not None:
                    hide_controller(session, index, name)

            mirror(ctrl, pad, args)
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
        if session is not None:
            session.restore()
            print("Controller visible to games again.")
        pygame.quit()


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


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        prog="ds4_to_xinput",
        description="Use a PlayStation (or other SDL-supported) controller as a virtual Xbox 360 controller.",
    )
    p.add_argument("--list", action="store_true", help="list detected controllers and exit")
    p.add_argument("--device", metavar="INDEX|NAME",
                   help="controller to use: index from --list or part of its name (default: first non-Xbox controller)")
    p.add_argument("--deadzone", type=float, default=0.08, metavar="0-0.9",
                   help="analog stick deadzone (default: 0.08)")
    p.add_argument("--rate", type=int, default=250, metavar="HZ",
                   help="updates per second (default: 250)")
    p.add_argument("--no-rumble", action="store_true", help="do not forward vibration")
    p.add_argument("--led", type=light_bar_color, metavar="COLOR",
                   help="light bar color: a name (red, purple...), hex (#ff8800) or 'off' (default: unchanged)")
    p.add_argument("--digital-triggers", type=float, nargs="?", const=0.05, metavar="THRESHOLD",
                   help="make L2/R2 on/off: any press above THRESHOLD (0-0.95, default 0.05) counts as fully pressed")
    p.add_argument("--no-hide", action="store_true",
                   help="Windows: do not hide the physical controller from games with HidHide")
    p.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)  # set by the UAC relaunch
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args = p.parse_args(argv)
    if not 0.0 <= args.deadzone < 0.9:
        p.error("--deadzone must be between 0 and 0.9")
    if args.rate < 1:
        p.error("--rate must be at least 1")
    if args.digital_triggers is not None and not 0.0 <= args.digital_triggers <= 0.95:
        p.error("--digital-triggers threshold must be between 0 and 0.95")
    return args


def main(argv=None):
    args = parse_args(argv)
    if args.list:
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
        return
    if not args.elevated:
        run(args)
        return
    # Elevated copy runs in its own window: keep it open so messages can be read.
    try:
        run(args)
    finally:
        input("Press Enter to close this window...")


if __name__ == "__main__":
    main()
