#!/usr/bin/env python3
"""Die Signalsaeule auf dem Pico W ueber Funk aktualisieren - ohne USB-Kabel.

    ./funkupdate-pico.py                  # bauen, anbieten, aufspielen
    ./funkupdate-pico.py 192.168.1.81     # andere Adresse (sonst: aus Home Assistant)
    ./funkupdate-pico.py --nur-bauen

Ablauf: pio baut pico/, die firmware.bin kommt nach Home Assistant
(/config/www, abrufbar unter /local/ - der Rechner selbst ist durch seine
Firewall von der Saeule aus nicht zu erreichen), die Saeule bekommt die Adresse
(POST /api/update?url=...), laedt die Datei, prueft sie und startet neu. Am
Ende wird die neue Fassung aus /api/state gelesen - erst dann gilt es als
gelungen. Das Gegenstueck fuer den Arduino ist funkupdate.py.
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
import time
import urllib.request

HA_SSH = "root@192.168.1.155"
HA_URL = "http://192.168.1.155:8123"
HA_DATEI = "signalsaeule-pico.bin"
HIER = pathlib.Path(__file__).resolve().parent
PROJEKT = HIER / "pico"
BIN = PROJEKT / ".pio" / "build" / "saeule-pico" / "firmware.bin"


def fassung() -> str:
    text = (PROJEKT / "src" / "main.cpp").read_text(encoding="utf-8")
    return re.search(r'VERSION\s*=\s*"([^"]+)"', text).group(1)


def zustand(host: str, frist: float = 5) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{host}/api/state", timeout=frist) as a:
            return json.load(a)
    except Exception:
        return None


def adresse_aus_ha() -> str | None:
    """Die Adresse, unter der Home Assistant die Saeule fuehrt."""
    try:
        env = dict(z.strip().split("=", 1) for z in
                   open(pathlib.Path.home() / ".config/homeassistant/crespina.env") if "=" in z)
        req = urllib.request.Request(env["HA_URL"] + "/api/states/sensor.og_zimmer_max_signalsaule_hardware",
                                     headers={"Authorization": "Bearer " + env["HA_TOKEN"]})
        with urllib.request.urlopen(req, timeout=8) as a:
            return json.load(a)["attributes"].get("ip")
    except Exception:
        return None


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    print("Baue …")
    bau = subprocess.run(["pio", "run", "-d", str(PROJEKT)], capture_output=True, text=True)
    if bau.returncode:
        print(bau.stdout[-2500:], bau.stderr[-1500:])
        return 1
    daten = BIN.read_bytes()
    soll = fassung()
    print(f"Fassung {soll}: {len(daten)} Byte")
    if "--nur-bauen" in sys.argv:
        print(BIN)
        return 0

    host = args[0] if args else adresse_aus_ha()
    if not host:
        print("Keine Adresse: als Argument angeben (Home Assistant kennt die Säule nicht)")
        return 1
    vorher = zustand(host)
    if not vorher:
        print(f"Die Säule antwortet nicht unter {host}")
        return 1
    print(f"Säule {host} hat {vorher.get('version')} auf {vorher.get('board')}")
    if vorher.get("board") != "Raspberry Pi Pico W":
        print("Das ist nicht die Pico-Säule - für den Arduino funkupdate.py nehmen")
        return 1

    with open(BIN, "rb") as f:
        ab = subprocess.run(["ssh", "-o", "BatchMode=yes", HA_SSH, f"cat > /config/www/{HA_DATEI}"], stdin=f)
    if ab.returncode:
        print("Ablegen in Home Assistant gescheitert")
        return 1
    url = f"{HA_URL}/local/{HA_DATEI}"
    try:
        with urllib.request.urlopen(url, timeout=15) as a:
            if a.read() != daten:
                print("Home Assistant liefert nicht dieselbe Datei aus")
                return 1
        print(f"Biete an: {url}")
        anfrage = urllib.request.Request(f"http://{host}/api/update?url={url}", method="POST", data=b"")
        with urllib.request.urlopen(anfrage, timeout=10) as a:
            print("Säule:", a.read().decode()[:100])
        start = time.time()
        weg = False
        while time.time() - start < 180:
            time.sleep(3)
            z = zustand(host, 4)
            if not z:
                weg = True
                continue
            u = z.get("update", {})
            if u.get("stand") == "fehler":
                print(f"GESCHEITERT bei {u.get('schritt')!r}, Zahl {u.get('code')} - alte Fassung läuft weiter")
                return 1
            if u.get("stand") == "bereit" and z.get("uptime_s", 999) < 120 and (weg or time.time() - start > 20):
                ist = z.get("version")
                if ist == soll:
                    print(f"FERTIG nach {time.time() - start:.0f} s: Säule meldet {ist}, Startgrund {z.get('start_grund')!r}")
                    return 0
                print(f"Neu gestartet, aber Fassung {ist} statt {soll}")
                return 1
        print("Zeit abgelaufen - die Säule hat sich nicht mit der neuen Fassung gemeldet")
        return 1
    finally:
        subprocess.run(["ssh", "-o", "BatchMode=yes", HA_SSH, f"rm -f /config/www/{HA_DATEI}"])


if __name__ == "__main__":
    sys.exit(main())
