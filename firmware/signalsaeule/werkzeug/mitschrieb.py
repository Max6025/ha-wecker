#!/usr/bin/env python3
"""Schreibt die serielle Ausgabe der Saeule mit und prueft nebenher jede Sekunde, ob sie per HTTP antwortet.

Aufruf: python3 mitschrieb.py <sekunden> [reset]   - mit 'reset' wird vorher /api/neustart geschickt.
Nicht mit `python3 -I` starten: pyserial liegt im Benutzerpfad.
"""
import sys, threading, time, urllib.request
import serial

IP = "192.168.1.81"
dauer = int(sys.argv[1]) if len(sys.argv) > 1 else 60
t0 = time.time()


def zeit():
    return f"{time.time() - t0:6.1f}"


def http():
    letzter = None
    while time.time() - t0 < dauer:
        try:
            urllib.request.urlopen(f"http://{IP}/api/ping", timeout=1.2).read()
            ok = True
        except Exception:
            ok = False
        if ok != letzter:
            print(zeit(), "HTTP", "ANTWORTET" if ok else "stumm", flush=True)
            letzter = ok
        time.sleep(1)


if len(sys.argv) > 2:
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://{IP}/api/neustart", method="POST"), timeout=3).read()
    except Exception as e:
        print(zeit(), "Neustart-Ruf:", e)
    print(zeit(), "Neustart geschickt", flush=True)
threading.Thread(target=http, daemon=True).start()
ser = None
while time.time() - t0 < dauer:
    try:
        if ser is None:
            ser = serial.Serial("/dev/ttyACM0", 115200, timeout=0.5)
            print(zeit(), "seriell offen", flush=True)
        z = ser.readline()
        if z:
            print(zeit(), "|", z.decode("utf-8", "replace").rstrip(), flush=True)
    except Exception as e:
        if ser is not None:
            print(zeit(), "seriell weg:", type(e).__name__, flush=True)
        try:
            ser and ser.close()
        except Exception:
            pass
        ser = None
        time.sleep(0.3)
