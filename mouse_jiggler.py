#!/usr/bin/env python3
"""Anti-idle per sessioni cloud gaming (GeForce NOW, Boosteroid).

Crea dispositivi virtuali via /dev/uinput (funziona su X11 e Wayland) e invia
input minimi a intervalli casuali, ma SOLO quando tu sei inattivo.

Rilevamento attività: legge gli eventi dai dispositivi reali (/dev/input/event*,
ignorando quelli virtuali creati da questo script).
  - se rilevi input reali -> lo script si mette in pausa
  - dopo --idle-after secondi (default 300 = 5 min) senza input reali -> riparte
  - appena torni attivo -> si rimette in pausa, e così via, finché non lo fermi

Modalità:
  mouse  -> micro-movimento del mouse (+N / -N, movimento netto zero)
  key    -> pressione di un tasto innocuo (SHIFT sinistro)
  pad    -> micro-movimento dello stick sinistro di un gamepad virtuale
            (attenzione: compare come secondo controller, può duplicare gli
            input di un pad reale; usalo solo se non ne hai uno collegato)
  all    -> mouse + key a rotazione (NON include il pad virtuale)

Servono permessi di lettura su /dev/input/event* (gruppo `input`) e di scrittura
su /dev/uinput.
"""
import argparse
import os
import random
import selectors
import signal
import sys
import time

import evdev
from evdev import AbsInfo, InputDevice, UInput, ecodes as e

VIRTUAL_NAMES = ("antiidle-mouse", "antiidle-kbd", "Antiidle Gamepad")
ACTIVITY_TYPES = (e.EV_KEY, e.EV_REL, e.EV_ABS)  # ignora EV_SYN / EV_MSC / EV_LED


def make_mouse():
    return UInput({e.EV_REL: [e.REL_X, e.REL_Y], e.EV_KEY: [e.BTN_LEFT]}, name=VIRTUAL_NAMES[0])


def make_kbd():
    return UInput({e.EV_KEY: [e.KEY_LEFTSHIFT]}, name=VIRTUAL_NAMES[1])


def make_pad():
    ax = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
    caps = {
        e.EV_KEY: [e.BTN_SOUTH, e.BTN_EAST, e.BTN_NORTH, e.BTN_WEST, e.BTN_START, e.BTN_SELECT],
        e.EV_ABS: [(e.ABS_X, ax), (e.ABS_Y, ax), (e.ABS_RX, ax), (e.ABS_RY, ax)],
    }
    return UInput(caps, name=VIRTUAL_NAMES[2], vendor=0x045E, product=0x028E)  # appare come pad Xbox 360


def do_mouse(ui, px):
    dx = random.choice([-1, 1]) * px
    ui.write(e.EV_REL, e.REL_X, dx); ui.syn(); time.sleep(0.05)
    ui.write(e.EV_REL, e.REL_X, -dx); ui.syn()


def do_key(ui):
    ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1); ui.syn(); time.sleep(0.08)
    ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0); ui.syn()


def do_pad(ui):
    v = random.choice([-1, 1]) * 9000  # ~27% di escursione, sopra la deadzone tipica
    ui.write(e.EV_ABS, e.ABS_X, v); ui.syn(); time.sleep(0.15)
    ui.write(e.EV_ABS, e.ABS_X, 0); ui.syn()


def is_input_device(dev):
    """True per mouse/tastiere/gamepad reali; esclude pulsanti di accensione, lid switch, ecc."""
    caps = dev.capabilities()
    if e.EV_REL in caps:
        return True
    keys = caps.get(e.EV_KEY, [])
    return e.KEY_A in keys or e.BTN_LEFT in keys or e.BTN_SOUTH in keys


class ActivityMonitor:
    """Ascolta i dispositivi di input reali e ricorda l'ultimo evento."""

    def __init__(self):
        self.sel = selectors.DefaultSelector()
        self.devs = {}  # path -> InputDevice
        self.last_real = time.monotonic()
        self.denied = 0

    def rescan(self):
        self.denied = 0
        for path in evdev.list_devices():
            if path in self.devs:
                continue
            try:
                dev = InputDevice(path)
            except PermissionError:
                self.denied += 1
                continue
            except OSError:
                continue
            if dev.name in VIRTUAL_NAMES or not is_input_device(dev):
                dev.close()
                continue
            os.set_blocking(dev.fd, False)
            self.sel.register(dev, selectors.EVENT_READ)
            self.devs[path] = dev
            print(f"  [monitor] {dev.name} ({path})", flush=True)

    def _drop(self, dev):
        try:
            self.sel.unregister(dev)
        except (KeyError, ValueError):
            pass
        self.devs.pop(dev.path, None)
        dev.close()

    def poll(self, timeout):
        """Aspetta fino a `timeout` secondi; ritorna True se c'è stato input reale."""
        got = False
        for key, _ in self.sel.select(timeout):
            dev = key.fileobj
            try:
                for ev in dev.read():
                    if ev.type in ACTIVITY_TYPES:
                        got = True
            except BlockingIOError:
                pass
            except OSError:  # dispositivo scollegato
                self._drop(dev)
        if got:
            self.last_real = time.monotonic()
        return got

    def close(self):
        for dev in list(self.devs.values()):
            self._drop(dev)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-m", "--mode", choices=["mouse", "key", "pad", "all"], default="all")
    p.add_argument("-i", "--interval", type=float, default=60, help="secondi medi tra un input e l'altro (default 60)")
    p.add_argument("-j", "--jitter", type=float, default=0.3, help="variazione casuale dell'intervallo, 0-1 (default 0.3)")
    p.add_argument("--pixels", type=int, default=3, help="ampiezza movimento mouse (default 3)")
    p.add_argument("--idle-after", type=float, default=300,
                   help="secondi senza input reali prima di riprendere (default 300 = 5 min)")
    p.add_argument("--always", action="store_true", help="ignora il rilevamento attività: invia sempre")
    p.add_argument("--delay", type=float, default=5, help="secondi di attesa iniziale, per dare focus alla finestra")
    a = p.parse_args()

    devs = {}
    if a.mode in ("mouse", "all"): devs["mouse"] = make_mouse()
    if a.mode in ("key", "all"): devs["key"] = make_kbd()
    # Il pad virtuale appare come SECONDO controller nel browser e può duplicare
    # gli input di un controller reale: lo creiamo solo se richiesto esplicitamente.
    if a.mode == "pad": devs["pad"] = make_pad()

    mon = ActivityMonitor()

    def stop(*_):
        mon.close()
        for d in devs.values(): d.close()
        print("\nUscita."); sys.exit(0)
    signal.signal(signal.SIGINT, stop); signal.signal(signal.SIGTERM, stop)

    if not a.always:
        mon.rescan()
        if not mon.devs:
            print("ATTENZIONE: nessun dispositivo di input leggibile "
                  f"({mon.denied} negati). Serve il gruppo `input` (o --always).", file=sys.stderr)
            stop()

    print(f"Modalità={a.mode}, intervallo≈{a.interval}s, riprende dopo {a.idle_after:.0f}s di inattività. "
          f"Parto tra {a.delay}s: metti il focus sulla finestra dello stream.", flush=True)
    time.sleep(a.delay)

    mon.last_real = time.monotonic()  # all'avvio sei considerato attivo
    order = list(devs)
    n = 0
    next_inject = 0.0
    paused = True
    next_rescan = time.monotonic() + 30

    while True:
        now = time.monotonic()
        idle = a.always or (now - mon.last_real >= a.idle_after)

        if idle and paused:
            paused = False
            next_inject = now  # primo input subito alla ripresa
            print(time.strftime("%H:%M:%S"), "inattivo -> RIPRENDO", flush=True)
        elif not idle and not paused:
            paused = True
            print(time.strftime("%H:%M:%S"), "input reale -> PAUSA", flush=True)

        if not paused and now >= next_inject:
            kind = order[n % len(order)]; n += 1
            if kind == "mouse": do_mouse(devs["mouse"], a.pixels)
            elif kind == "key": do_key(devs["key"])
            else: do_pad(devs["pad"])
            print(time.strftime("%H:%M:%S"), "->", kind, flush=True)
            next_inject = time.monotonic() + max(1, a.interval * (1 + random.uniform(-a.jitter, a.jitter)))

        # prossima scadenza: iniezione, fine pausa, o rescan
        if paused:
            wait = mon.last_real + a.idle_after - now
        else:
            wait = next_inject - now
        wait = max(0.05, min(wait, 1.0))

        if a.always:
            time.sleep(wait)
        else:
            mon.poll(wait)
            if time.monotonic() >= next_rescan:
                mon.rescan(); next_rescan = time.monotonic() + 30


if __name__ == "__main__":
    main()
