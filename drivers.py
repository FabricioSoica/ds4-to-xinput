"""
First-run driver setup for the packaged Windows .exe.

The .exe carries the official, signed installers of ViGEmBus (required) and
HidHide (recommended). When one of them is missing, the user is asked before
anything is installed. Run from source, only the instructions are shown.
"""

import ctypes
import hashlib
import os
import platform
import subprocess
import sys

import hidhide

try:
    import winreg
except ImportError:  # not Windows
    winreg = None

SILENT_ARGS = ["/exenoui", "/qn", "/norestart"]
EXIT_OK = 0
EXIT_CANCELLED = 1602
EXIT_BUSY = 1618
EXIT_RESTART = (1641, 3010)

_BUNDLE_DIR = os.path.join(getattr(sys, "_MEIPASS", ""), "drivers")
_DECLINED_FILE = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                              "ds4-to-xinput", "hidhide-declined")


class Driver:
    def __init__(self, name, service, purpose, url, sha256, architectures):
        self.name = name
        self.service = service
        self.purpose = purpose
        self.url = url
        self.sha256 = sha256
        self.architectures = architectures

    @property
    def file_name(self):
        return self.url.rsplit("/", 1)[1]

    @property
    def installer(self):
        return os.path.join(_BUNDLE_DIR, self.file_name)

    def is_installed(self):
        if self is HIDHIDE and hidhide.find_cli():
            return True
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SYSTEM\CurrentControlSet\Services\%s" % self.service):
                return True
        except OSError:
            return False

    def can_install(self):
        return platform.machine().upper() in self.architectures and os.path.isfile(self.installer)


VIGEMBUS = Driver(
    "ViGEmBus", "ViGEmBus", "required: creates the virtual Xbox controller",
    "https://github.com/nefarius/ViGEmBus/releases/download/v1.22.0/ViGEmBus_1.22.0_x64_x86_arm64.exe",
    "89220a7865076b342892f98865f3499fb7c4cfd673159e89d352c360fd014c6a", ("AMD64", "ARM64"))
HIDHIDE = Driver(
    "HidHide", "HidHide", "recommended: hides the PlayStation controller from games",
    "https://github.com/nefarius/HidHide/releases/download/v1.5.230.0/HidHide_1.5.230_x64.exe",
    "f4bbbcb82e6258641b887c74bc81c4c5f66e4aa811808dfc304347687b7605f6", ("AMD64",))


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def missing(want_hidhide=True):
    """Drivers that are not installed and that this program can install."""
    if winreg is None:
        return []
    wanted = [VIGEMBUS, HIDHIDE] if want_hidhide else [VIGEMBUS]
    return [d for d in wanted if not d.is_installed() and d.can_install()]


# --------------------------------------------------------------------------
# Asking
# --------------------------------------------------------------------------

def _ask(question):
    try:
        return input(question).strip().lower() in ("", "y", "yes")
    except EOFError:  # no console to answer from
        return False


def _remember_declined():
    try:
        os.makedirs(os.path.dirname(_DECLINED_FILE), exist_ok=True)
        with open(_DECLINED_FILE, "w"):
            pass
    except OSError:
        pass


def offer_setup(want_hidhide=True):
    """Offer to install missing drivers. Returns True if setup ran (a restart is
    then needed), False to carry on. HidHide is optional, so "no" is remembered."""
    todo = missing(want_hidhide and not os.path.exists(_DECLINED_FILE))
    if not todo:
        return False
    print("First-time setup. These drivers are missing:\n")
    for driver in todo:
        print("  - %s (%s)" % (driver.name, driver.purpose))
    print("\nThe official installers are included. Windows will ask for permission,\n"
          "and the PC must be restarted afterwards.\n")
    if not _ask("Install now? [Y/n] "):
        if HIDHIDE in todo:
            _remember_declined()
        print("Nothing was installed. To do it later, run:  ds4-to-xinput.exe --install-drivers\n")
        return False
    if hidhide.is_admin():
        install(todo)
        return True
    if hidhide.relaunch_as_admin(["--install-drivers", "--elevated"]):
        print("Setup continues in the new window.")
        return True
    print("Permission denied; nothing was installed.\n")
    return False


# --------------------------------------------------------------------------
# Installing (needs administrator rights)
# --------------------------------------------------------------------------

def _run_installer(driver):
    if sha256_of(driver.installer) != driver.sha256:
        return "the installer is damaged; download ds4-to-xinput again"
    try:
        code = subprocess.call([driver.installer] + SILENT_ARGS)
    except OSError as exc:
        return str(exc)
    if code == EXIT_OK or code in EXIT_RESTART:
        return None
    if code == EXIT_CANCELLED:
        return "cancelled"
    if code == EXIT_BUSY:
        return "another installation is in progress; finish it and try again"
    return "the installer failed with code %d" % code


def install(todo):
    """Install the given drivers one by one. Returns True if all succeeded."""
    if not todo:
        print("All drivers are already installed.")
        return True
    # PyInstaller points the DLL search path at its own folder; installers must not inherit it.
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    failed = []
    for driver in todo:
        print("Installing %s, this can take a minute..." % driver.name, flush=True)
        problem = _run_installer(driver)
        if problem:
            failed.append(driver)
            print("  Failed: %s." % problem)
            print("  You can install it yourself: %s" % driver.url)
        else:
            print("  Done.")
    if len(failed) < len(todo):
        print("\nNow RESTART THE PC, then open ds4-to-xinput again.")
    return not failed
