# ds4-to-xinput

Use a **PlayStation controller as an Xbox 360 controller** — in one small Python script, no GUI, no background services.

Games that only understand Xbox (XInput) controllers will see your DualShock 4 (or DualSense, Switch Pro, generic pad…) as a regular Xbox 360 controller. Vibration from the game is sent back to your controller.

![ds4-to-xinput running, and what the game sees without and with it](assets/demo.svg)

## How it works

```
PS controller ──SDL (pygame-ce)──> ds4_to_xinput.py ──vgamepad──> virtual Xbox 360 pad ──> game
              <────────────────── rumble ─────────────────────────────────────────────────
```

- Reads the controller through **SDL**, the same library Steam uses, so USB and Bluetooth both work and buttons are mapped by name, not by guessing indexes.
- Creates the virtual pad with **[vgamepad](https://github.com/yannbouteiller/vgamepad)** (ViGEmBus on Windows, uinput on Linux).
- Keeps reading while the game window has focus.
- Never reads back its own virtual Xbox pad.
- Waits and reconnects if the controller is unplugged.
- **Windows + [HidHide](https://github.com/nefarius/HidHide):** hides the PlayStation controller from games while it runs, so they see *only* the Xbox pad (no double input, no camera spinning when you hold L2/R2). Everything is restored when you close it.

## Quick start (Windows, no Python needed)

1. Download **`ds4-to-xinput.exe`** from the [latest release](https://github.com/FabricioSoica/ds4-to-xinput/releases/latest) and double-click it.
2. The first time, it offers to install the drivers it needs ([ViGEmBus](https://github.com/nefarius/ViGEmBus) and [HidHide](https://github.com/nefarius/HidHide)). Press Enter, accept the Windows permission prompt, and **restart the PC**.
3. Open it again, connect the controller and leave the window open while you play.

The official driver installers are inside the `.exe`, so nothing else is downloaded, and nothing is installed without asking. The drivers stay installed; remove them in *Settings → Apps*.

The `.exe` is not code-signed, so Windows SmartScreen or an antivirus may warn about it. If you'd rather not trust it, run the script from source as described below.

## Requirements

- Python 3.8 or newer (not needed for the `.exe`)
- **Windows 10/11** (ViGEmBus driver) or **Linux** (uinput)
- Any controller SDL recognizes: DualShock 4, DualSense, Switch Pro, most generic pads
- Recommended on Windows: **HidHide** ([download](https://github.com/nefarius/HidHide/releases)), reboot after installing

## Install from source

```bash
pip install -r requirements.txt
```

**Windows:** installing `vgamepad` opens the **ViGEmBus** driver installer — accept it. If it doesn't open, download the installer from <https://github.com/nefarius/ViGEmBus/releases>, run it and reboot.

**Linux:** your user needs write access to `/dev/uinput`:

```bash
sudo modprobe uinput
echo 'KERNEL=="uinput", MODE="0660", GROUP="input"' | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo usermod -aG input "$USER"   # log out and back in afterwards
```

## Use

```bash
python ds4_to_xinput.py
```

With the `.exe`, use `ds4-to-xinput.exe` instead of `python ds4_to_xinput.py` in every command here.

Leave it running while you play; `Ctrl+C` to stop. On Windows you can also just double-click **`run.bat`** (installs the dependencies on first run).

| Option | What it does |
| --- | --- |
| `--list` | List detected controllers (and versions, for bug reports) and exit |
| `--device 1` / `--device dualsense` | Pick a controller by index or part of its name |
| `--deadzone 0.12` | Stick deadzone, 0–0.9 (default 0.08) — raise it if a stick drifts |
| `--rate 500` | Updates per second, 1–1000 (default 250) |
| `--no-rumble` | Don't forward vibration |
| `--led red` / `--led "#ff8800"` / `--led off` | Light bar color (name or hex), or turn it off |
| `--digital-triggers` | L2/R2 become on/off: the slightest press counts as fully pressed |
| `--digital-triggers 0.3` | Same, but only presses beyond 30% count |
| `--no-hide` | Windows: don't hide the PlayStation controller with HidHide |
| `--map touchpad=start` | Remap a button; repeat it for more (see [below](#remapping-buttons)) |
| `--save-config` | Save the options you passed to the settings file and exit |
| `--config FILE` / `--no-config` | Use another settings file / ignore it |
| `--install-drivers` | Windows `.exe`: install the missing drivers and exit |
| `--licenses` | Show third-party licenses and exit |

Everything is optional; with no options the controller behaves exactly as described above. Options can be combined:

```bash
python ds4_to_xinput.py --led purple --digital-triggers
```

`run.bat` passes options through too (`run.bat --led off`).

### Settings file

To avoid repeating options, add `--save-config` once:

```bash
python ds4_to_xinput.py --led purple --digital-triggers --map mute=guide --save-config
```

This writes `ds4-to-xinput.ini` next to the program, which is then loaded on every start. You can also edit it by hand:

```ini
[options]
led = purple
digital-triggers = 0.05
deadzone = 0.1
no-rumble = no

[buttons]
mute = guide
touchpad = start
```

Options on the command line win over the file. Delete the file to go back to the defaults.

### Remapping buttons

`--map PLAYSTATION=XBOX`, for example `--map cross=b --map circle=a`.

- **PlayStation:** `cross` `circle` `square` `triangle` `l1` `r1` `l2` `r2` `l3` `r3` `share` `options` `ps` `touchpad` `mute` `up` `down` `left` `right`
- **Xbox:** `a` `b` `x` `y` `lb` `rb` `lt` `rt` `ls` `rs` `back` `start` `guide` `up` `down` `left` `right`, or `none` to disable

`mute` is the DualSense microphone button; it does nothing unless you map it. A button mapped to `lt`/`rt` presses the trigger fully; `l2`/`r2` mapped to a button press it at half travel.

### Hiding the PlayStation controller (Windows)

Without it, many games read **both** controllers: the "Wireless Controller" as a DirectInput device and the virtual Xbox pad. That causes doubled input and odd effects — e.g. L2/R2 being read as a camera axis.

Install **HidHide** and reboot. Then just run the script: it whitelists itself, hides the controller it is using, and undoes it all on exit (Ctrl+C or closing the window). If HidHide needs administrator rights, the script asks for them (UAC) and continues in a new window. If the game was already open, restart it.

If the script is ever killed abruptly, the next run restores the controller first. To unhide it manually, open *HidHide Configuration Client* and untick it.

## Button mapping

| PlayStation | Xbox |
| --- | --- |
| Cross / Circle / Square / Triangle | A / B / X / Y |
| L1 / R1 | LB / RB |
| L2 / R2 | LT / RT (analog) |
| L3 / R3 | LS / RS |
| Share (Create) / touchpad click | Back |
| Options | Start |
| PS | Guide |
| D-pad, sticks | D-pad, sticks |

This is the default; everything except the sticks can be [remapped](#remapping-buttons).

## Troubleshooting

- **"The ViGEmBus driver is not installed"** — run `ds4-to-xinput.exe --install-drivers`, or install it from [its releases page](https://github.com/nefarius/ViGEmBus/releases) and restart the PC.
- **`Failed to build 'pygame'`** — you have the original `pygame`, which has no prebuilt package for newer Python versions. Run `pip uninstall pygame` and `pip install pygame-ce`.
- **Double input, or the camera spins while holding L2/R2** — the game reads both controllers. Install [HidHide](https://github.com/nefarius/HidHide/releases), reboot, run the script again and restart the game.
- **The light bar keeps changing color** — Steam sets its own color on the controller. The script puts yours back about once a second; to stop the flicker, close Steam or turn off *Steam Input for PlayStation controllers*.
- **Nothing happens in a Steam game** — Steam is also converting the controller. Turn off *Settings → Controller → Steam Input for PlayStation controllers*, or disable Steam Input for that game.
- **"Waiting for a controller..." forever** — run with `--list` to see what SDL detects; close DS4Windows or similar tools that may hold the controller.
- **Stick drifts** — raise `--deadzone`.

Still stuck? [Open an issue](https://github.com/FabricioSoica/ds4-to-xinput/issues/new/choose) with the output of `--list`.

## Building the .exe

```bash
pip install -r requirements.txt pyinstaller
python build_exe.py
```

The result is `dist/ds4-to-xinput.exe`. The script downloads the official driver installers and checks their SHA-256 before packing them.

## License

[MIT](LICENSE). The `.exe` also contains third-party software, listed in [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt).
