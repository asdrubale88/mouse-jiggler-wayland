# mouse-jiggler-wayland

Anti-idle tool for cloud gaming sessions (GeForce NOW, Boosteroid) on Linux.
It works on **Wayland and X11** because it creates virtual input devices through
`/dev/uinput` (via `python-evdev`), with no daemon and no `sudo` at runtime.

It is **activity-aware**: while you use your real mouse, keyboard or controller it
stays paused. After 5 minutes without real input it starts sending tiny inputs, and it
pauses again as soon as you come back.

## How it works

- Every ~60 s (±30% random jitter) it sends one small input, rotating between:
  - `mouse`: a few pixels to one side and back (net movement zero)
  - `key`: a press of left Shift
  - `pad`: a small left-stick wiggle on a virtual gamepad (only with `-m pad`, see note)
- It watches the real devices in `/dev/input/event*` and ignores its own virtual ones.
- The stream window must have focus, because input goes to the focused window.

## Install

```bash
sudo pacman -S python-evdev        # Arch / CachyOS; elsewhere: pip install evdev
```

Let your user write to `/dev/uinput` and read `/dev/input/event*`, and load the module at boot:

```bash
echo 'KERNEL=="uinput", GROUP="input", MODE="0660"' | sudo tee /etc/udev/rules.d/99-uinput.rules
echo uinput | sudo tee /etc/modules-load.d/uinput.conf
sudo usermod -aG input $USER
sudo modprobe uinput
```

Log out and in (or `newgrp input`) so the group applies. The `input` group can read all
input devices, including keyboards: add yourself only if you accept that.

## Usage

```bash
python mouse_jiggler.py                    # mouse + key, resume after 5 min idle
python mouse_jiggler.py -i 30              # one input every ~30 s
python mouse_jiggler.py --idle-after 600   # resume after 10 min of no real input
python mouse_jiggler.py -m mouse --pixels 10
python mouse_jiggler.py --always           # ignore activity detection
```

| Option | Default | Meaning |
|---|---|---|
| `-m, --mode` | `all` | `mouse`, `key`, `pad`, or `all` (= mouse + key) |
| `-i, --interval` | `60` | average seconds between inputs |
| `-j, --jitter` | `0.3` | random variation of the interval (0-1) |
| `--pixels` | `3` | mouse movement amplitude |
| `--idle-after` | `300` | seconds without real input before resuming |
| `--always` | off | never pause |
| `--delay` | `5` | seconds to wait at start, to focus the stream window |

Stop with Ctrl+C.

### Note on the virtual gamepad

`-m pad` creates a virtual Xbox 360 pad. Browsers see it as a **second controller**, which
can duplicate the inputs of a real one, so `all` does not include it. Use `pad` only if
you have no real controller connected.

## Caveats

- This only generates input. It does not bypass session length limits or queues, and
  it may go against the terms of service of the streaming provider. Use at your own risk.
- Whether a service counts virtual input as activity is decided server-side and not guaranteed.

## License

GPL-3.0, see `LICENSE`.
