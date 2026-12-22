"""
Hide the physical controller from games with HidHide (Windows only), so a
game sees just the virtual Xbox pad instead of both controllers.

https://github.com/nefarius/HidHide

While ds4_to_xinput runs, the PlayStation controller is hidden from every
program except this one (its Python interpreter, or the packaged .exe). Everything is
restored on exit. If the script is killed before it can clean up, the next
run restores the previous state first (kept in %LOCALAPPDATA%).
"""

import ctypes
import json
import os
import re
import subprocess
import sys
import threading

try:
    import winreg
except ImportError:  # not Windows
    winreg = None

ERROR_ELEVATION_REQUIRED = 740

_REG_KEY = r"SOFTWARE\Nefarius Software Solutions e.U.\Nefarius Software Solutions e.U. HidHide"
_STATE_FILE = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                           "ds4-to-xinput", "hidhide-state.json")

_VID_RE = re.compile(r"vid[_&](?:0002)?([0-9a-f]{4})")
_PID_RE = re.compile(r"pid[_&]([0-9a-f]{4})")


class HidHideError(Exception):
    def __init__(self, message, needs_admin=False):
        super().__init__(message)
        self.needs_admin = needs_admin


# --------------------------------------------------------------------------
# Locating and running HidHideCLI
# --------------------------------------------------------------------------

def find_cli():
    """Path to HidHideCLI.exe, or None if HidHide is not installed."""
    if sys.platform != "win32":
        return None
    candidates = []
    if winreg is not None:
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CLASSES_ROOT):
            try:
                with winreg.OpenKey(hive, _REG_KEY) as key:
                    folder = winreg.QueryValueEx(key, "Path")[0]
                candidates += [os.path.join(folder, "HidHideCLI.exe"),
                               os.path.join(folder, "x64", "HidHideCLI.exe")]
            except OSError:
                pass
    for env in ("ProgramFiles", "ProgramW6432"):
        base = os.environ.get(env)
        if base:
            folder = os.path.join(base, "Nefarius Software Solutions", "HidHide")
            candidates += [os.path.join(folder, "HidHideCLI.exe"),
                           os.path.join(folder, "x64", "HidHideCLI.exe")]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _decode(data):
    if not data:
        return ""
    if b"\x00" in data:
        try:
            return data.decode("utf-16-le")
        except UnicodeDecodeError:
            pass
    for encoding in ("utf-8", "mbcs"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            pass
    return data.decode("latin-1")


def _run(cli, *args):
    try:
        proc = subprocess.run(
            [cli] + list(args),
            stdin=subprocess.DEVNULL,  # with a pipe on stdin the CLI waits for script input
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=15,
        )
    except OSError as exc:
        raise HidHideError(str(exc), needs_admin=getattr(exc, "winerror", None) == ERROR_ELEVATION_REQUIRED)
    except subprocess.TimeoutExpired:
        raise HidHideError("HidHideCLI timed out")
    err = _decode(proc.stderr).strip()
    if err:  # the CLI reports errors on stderr and still exits with 0
        raise HidHideError(err, needs_admin="access" in err.lower() or "denied" in err.lower())
    return _decode(proc.stdout)


def _quoted_values(text, command):
    """Parse lines like  --dev-hide "PATH"  into [PATH, ...]."""
    values = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith(command):
            values.append(line[len(command):].strip().strip('"'))
    return values


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(extra_args=()):
    """Restart this program elevated (UAC prompt). Returns True if it started."""
    args = sys.argv[1:] + list(extra_args)
    if getattr(sys, "frozen", False):  # packaged .exe: sys.executable is the program itself
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        args.insert(0, os.path.abspath(sys.argv[0]))
    params = subprocess.list2cmdline(args)
    result = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, os.getcwd(), 1)
    return result > 32


# --------------------------------------------------------------------------
# Device matching
# --------------------------------------------------------------------------

def ids_from_sdl_guid(guid):
    """(vendor_id, product_id) from an SDL2 joystick GUID string, or (None, None)."""
    if not guid or len(guid) < 20:
        return None, None
    try:
        vendor = int(guid[10:12] + guid[8:10], 16)
        product = int(guid[18:20] + guid[16:18], 16)
    except ValueError:
        return None, None
    if not vendor:
        return None, None
    return vendor, product


def _path_matches(path, vendor, product):
    path = path.lower()
    vid = _VID_RE.search(path)
    pid = _PID_RE.search(path)
    if not vid or int(vid.group(1), 16) != vendor:
        return False
    return product is None or (pid is not None and int(pid.group(1), 16) == product)


# --------------------------------------------------------------------------
# Session: everything we change is recorded and undone on exit
# --------------------------------------------------------------------------

class HidHideSession:
    def __init__(self, cli):
        self.cli = cli
        self._lock = threading.Lock()
        self.hidden = []       # device instance paths we hid
        self.registered = []   # application paths we whitelisted
        self.cloak_was_on = None
        self._console_handler = None

    # -- setup ------------------------------------------------------------

    def start(self):
        """Restore leftovers of a previous crashed run, whitelist our Python
        interpreter and install an exit handler. Raises HidHideError."""
        self._restore_from_file()
        self.cloak_was_on = "--cloak-on" in _run(self.cli, "--cloak-state")

        current = {p.lower() for p in _quoted_values(_run(self.cli, "--app-list"), "--app-reg")}
        apps = []
        for exe in (sys.executable, getattr(sys, "_base_executable", None)):
            if exe:
                exe = os.path.realpath(exe)
                if exe.lower() not in current and exe not in apps:
                    apps.append(exe)
        if apps:
            args = []
            for exe in apps:
                args += ["--app-reg", exe]
            _run(self.cli, *args)
            self.registered += apps
        self._save()
        self._install_console_handler()

    def hide(self, vendor, product=None):
        """Hide every present HID device of the controller with these USB ids.
        Returns the list of newly hidden paths."""
        groups = json.loads(_run(self.cli, "--dev-gaming") or "[]")
        already = {p.lower() for p in _quoted_values(_run(self.cli, "--dev-list"), "--dev-hide")}
        targets = []
        for group in groups:
            devices = [d for d in group.get("devices", []) if d.get("present")]
            if any(_path_matches(d.get("deviceInstancePath", ""), vendor, product) for d in devices):
                for d in devices:
                    path = d.get("deviceInstancePath")
                    if path and path.lower() not in already and path not in targets:
                        targets.append(path)

        args = []
        for path in targets:
            args += ["--dev-hide", path]
        if not self.cloak_was_on:
            args.append("--cloak-on")
        if args:
            _run(self.cli, *args)
        with self._lock:
            self.hidden += targets
        self._save()
        return targets

    # -- teardown ---------------------------------------------------------

    def restore(self):
        with self._lock:
            hidden, self.hidden = self.hidden, []
            registered, self.registered = self.registered, []
            cloak_was_on, self.cloak_was_on = self.cloak_was_on, None
        self._undo(hidden, registered, cloak_was_on)
        self._remove_file()

    def _undo(self, hidden, registered, cloak_was_on):
        args = []
        for path in hidden:
            args += ["--dev-unhide", path]
        for exe in registered:
            args += ["--app-unreg", exe]
        if cloak_was_on is False:
            args.append("--cloak-off")
        if args:
            try:
                _run(self.cli, *args)
            except HidHideError as exc:
                print("HidHide: could not restore everything: %s" % exc)

    def _install_console_handler(self):
        """Undo changes when the console window is closed (no finally runs then)."""
        try:
            handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

            def handler(event):
                if event in (2, 5, 6):  # CLOSE, LOGOFF, SHUTDOWN
                    self.restore()
                return 0  # let the default handling continue

            self._console_handler = handler_type(handler)  # keep a reference
            ctypes.windll.kernel32.SetConsoleCtrlHandler(self._console_handler, True)
        except Exception:
            pass

    # -- crash recovery ---------------------------------------------------

    def _save(self):
        try:
            os.makedirs(os.path.dirname(_STATE_FILE), exist_ok=True)
            with open(_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"hidden": self.hidden, "registered": self.registered,
                           "cloak_was_on": self.cloak_was_on}, f)
        except OSError:
            pass

    def _remove_file(self):
        try:
            os.remove(_STATE_FILE)
        except OSError:
            pass

    def _restore_from_file(self):
        try:
            with open(_STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            return
        print("HidHide: restoring devices left hidden by a previous run.")
        self._undo(state.get("hidden", []), state.get("registered", []), state.get("cloak_was_on"))
        self._remove_file()
