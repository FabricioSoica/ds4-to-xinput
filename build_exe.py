#!/usr/bin/env python3
"""
Build dist/ds4-to-xinput.exe (Windows).

    pip install -r requirements.txt pyinstaller
    python build_exe.py

Downloads the official driver installers once (into build/drivers), checks
their SHA-256 and packs them into the .exe together with the program.
"""

import os
import urllib.request

import PyInstaller.__main__

import drivers

ROOT = os.path.dirname(os.path.abspath(__file__))
DOWNLOADS = os.path.join(ROOT, "build", "drivers")


def fetch(driver):
    path = os.path.join(DOWNLOADS, driver.file_name)
    if not os.path.isfile(path):
        print("Downloading %s" % driver.url)
        urllib.request.urlretrieve(driver.url, path)
    if drivers.sha256_of(path) != driver.sha256:
        raise SystemExit("Unexpected SHA-256, delete it and try again: %s" % path)
    return path


def main():
    os.makedirs(DOWNLOADS, exist_ok=True)
    args = ["--onefile", "--console", "--noconfirm", "--name", "ds4-to-xinput",
            "--collect-binaries", "vgamepad",
            "--distpath", os.path.join(ROOT, "dist"),
            "--workpath", os.path.join(ROOT, "build"),
            "--specpath", os.path.join(ROOT, "build"),
            "--add-data", os.path.join(ROOT, "THIRD_PARTY_LICENSES.txt") + os.pathsep + "."]
    for driver in (drivers.VIGEMBUS, drivers.HIDHIDE):
        args += ["--add-data", fetch(driver) + os.pathsep + "drivers"]
    PyInstaller.__main__.run(args + [os.path.join(ROOT, "ds4_to_xinput.py")])


if __name__ == "__main__":
    main()
