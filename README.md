# ds4-to-xinput

Use a **PlayStation controller as an Xbox 360 controller** — in one small Python script, no GUI, no background services.

Games that only understand Xbox (XInput) controllers will see your DualShock 4 (or DualSense, Switch Pro, generic pad…) as a regular Xbox 360 controller. Vibration from the game is sent back to your controller.

*[Português abaixo](#português)*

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

## Requirements

- Python 3.8 or newer
- **Windows 10/11** (ViGEmBus driver) or **Linux** (uinput)
- Any controller SDL recognizes: DualShock 4, DualSense, Switch Pro, most generic pads
- Recommended on Windows: **HidHide** ([download](https://github.com/nefarius/HidHide/releases)), reboot after installing

## Install

```bash
pip install -r requirements.txt
```

**Windows:** installing `vgamepad` opens the **ViGEmBus** driver installer — accept it. If it doesn't open, install `ViGEmBus_Setup_x64.msi` from <https://github.com/nefarius/ViGEmBus/releases> and reboot.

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

Leave it running while you play; `Ctrl+C` to stop. On Windows you can also just double-click **`run.bat`** (installs the dependencies on first run).

| Option | What it does |
| --- | --- |
| `--list` | List detected controllers and exit |
| `--device 1` / `--device dualsense` | Pick a controller by index or part of its name |
| `--deadzone 0.12` | Stick deadzone, 0–0.9 (default 0.08) — raise it if a stick drifts |
| `--rate 500` | Updates per second (default 250) |
| `--no-rumble` | Don't forward vibration |
| `--no-hide` | Windows: don't hide the PlayStation controller with HidHide |

### Hiding the PlayStation controller (Windows)

Without it, many games read **both** controllers: the "Wireless Controller" as a DirectInput device and the virtual Xbox pad. That causes doubled input and odd effects — e.g. L2/R2 being read as a camera axis.

Install **HidHide** and reboot. Then just run the script: it whitelists its own Python, hides the controller it is using, and undoes it all on exit (Ctrl+C or closing the window). If HidHide needs administrator rights, the script asks for them (UAC) and continues in a new window. If the game was already open, restart it.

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

## Troubleshooting

- **`Failed to build 'pygame'`** — you have the original `pygame`, which has no prebuilt package for newer Python versions. Run `pip uninstall pygame` and `pip install pygame-ce`.
- **Double input, or the camera spins while holding L2/R2** — the game reads both controllers. Install [HidHide](https://github.com/nefarius/HidHide/releases), reboot, run the script again and restart the game.
- **Nothing happens in a Steam game** — Steam is also converting the controller. Turn off *Settings → Controller → Steam Input for PlayStation controllers*, or disable Steam Input for that game.
- **"Waiting for a controller..." forever** — run with `--list` to see what SDL detects; close DS4Windows or similar tools that may hold the controller.
- **Stick drifts** — raise `--deadzone`.

## License

[MIT](LICENSE)

---

## Português

Use um **controle de PlayStation como controle de Xbox 360**. Jogos que só aceitam controle de Xbox (XInput) passam a enxergar o seu DualShock 4 (ou DualSense, Pro Controller, controle genérico…) como um Xbox 360 comum, com vibração.

**Instalar:**

```bash
pip install -r requirements.txt
```

No Windows, aceite o instalador do driver **ViGEmBus** que abre durante a instalação (ou baixe em <https://github.com/nefarius/ViGEmBus/releases> e reinicie o PC).

**Usar:**

```bash
python ds4_to_xinput.py
```

Ou dê dois cliques no **`run.bat`**. Deixe a janela aberta enquanto joga; `Ctrl+C` para sair. Opções: `--list`, `--device`, `--deadzone`, `--rate`, `--no-rumble`, `--no-hide` (veja a tabela acima).

**Esconder o controle de PS (Windows, recomendado):** instale o [HidHide](https://github.com/nefarius/HidHide/releases) e reinicie o PC. O script passa a esconder o "Wireless Controller" dos jogos enquanto roda, e o jogo vê só o controle de Xbox. Sem isso, muitos jogos leem os dois controles (comando duplicado, câmera girando ao segurar L2/R2). Tudo volta ao normal quando você fecha o script. Se pedir permissão de administrador, aceite.

**Problemas comuns:**

- **`Failed to build 'pygame'`** → `pip uninstall pygame` e `pip install pygame-ce`.
- **Comando duplicado / câmera girando com L2/R2** → instale o HidHide (acima), reinicie o PC e abra o jogo de novo.
- **Não funciona em jogo da Steam** → desative *Configurações → Controle → Steam Input para controles PlayStation*.
- **Fica em "Waiting for a controller..."** → rode com `--list` e feche o DS4Windows ou programas parecidos.
- **Analógico andando sozinho** → aumente o `--deadzone`.
