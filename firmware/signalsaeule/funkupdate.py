#!/usr/bin/env python3
"""Die Signalsaeule ueber Funk aktualisieren - ohne USB-Kabel.

    ./funkupdate.py                 # bauen, anbieten, aufspielen (Saeule, 192.168.1.44)
    ./funkupdate.py 192.168.1.44    # andere Adresse
    ./funkupdate.py --nur-bauen     # nur die .ota-Datei erzeugen
    ./funkupdate.py --vom-rechner   # Datei von diesem Rechner statt von HA anbieten
    ./funkupdate.py --schaltbox     # statt der Saeule die Schaltbox auf dem UNO R4
                                    # (firmware/schaltbox/schaltbox-r4, 192.168.1.81)
    ./funkupdate.py --trotzdem      # auch aufspielen, wenn das Geraet sich als etwas anderes meldet

Aufgespielt wird nur, wenn sich das Geraet unter der Adresse als das meldet, wofuer das Programm
gebaut ist ("typ" in /api/state: saeule oder box). Am 15.12.2026 hat ein Aufruf mit --help das
Saeulen-Programm auf die Schaltbox gespielt: es gab keine Hilfe, unbekannte Schalter wurden
uebergangen, und die Vorgabe-Adresse war noch die der alten Saeule - dort sitzt die Schaltbox.

Ablauf: Sketch uebersetzen, die .bin ins OTA-Format von Arduino packen
(LZSS + Kopf mit Pruefsumme), die Datei nach Home Assistant legen
(/config/www, abrufbar unter /local/ - der Rechner selbst ist durch seine
Firewall von der Saeule aus nicht zu erreichen) und der Saeule die Adresse
schicken (POST /api/update?url=...). Der WLAN-Prozessor der Saeule laedt die
Datei, prueft sie und spielt sie auf. Am Ende wird die neue Fassung aus
/api/state gelesen - erst dann gilt das Update als gelungen.

Braucht eine Saeule ab Firmware 1.27.0 (die erste mit /api/update); die kommt
einmal per USB drauf.
"""
from __future__ import annotations

import http.server
import json
import pathlib
import re
import socket
import subprocess
import os
import sys
import threading
import time
import urllib.request
import zlib

HA_SSH = "root@192.168.1.155"
HA_URL = "http://192.168.1.155:8123"
HA_DATEI = "signalsaeule.ota"

HIER = pathlib.Path(__file__).resolve().parent
SKETCH = HIER / "signalsaeule"
BAU = HIER / "build"
NAME = "Säule"
TYP = "saeule"                         # was das Geraet in /api/state als "typ" melden muss
HOST = "192.168.1.44"
SCHALTER = {"--schaltbox", "--nur-bauen", "--vom-rechner", "--trotzdem", "--help"}
if "--schaltbox" in sys.argv:
    # dieselbe Hardware, derselbe Weg - nur ein anderer Sketch
    SKETCH = HIER.parent / "schaltbox" / "schaltbox-r4"
    BAU = HIER.parent / "schaltbox" / "build-r4"
    HA_DATEI = "schaltbox-r4.ota"
    NAME = "Schaltbox"
    TYP = "box"
    # BOX_HOST=<Adresse> davor, wenn die Box per DHCP eine andere bekommen hat (16.12.2026: .77 statt .81)
    HOST = os.environ.get("BOX_HOST", "192.168.1.81")
FQBN = "arduino:renesas_uno:unor4wifi"
MAGIC_UNOR4WIFI = 0x23411002          # USB-Kennung 2341:1002, prueft der WLAN-Prozessor

# LZSS wie in Arduino_ESP32_OTA (src/decompress/lzss.h), nach Okumura
EI, EJ, P = 11, 4, 1
N = 1 << EI
F = (1 << EJ) + P


def lzss_packen(daten: bytes) -> bytes:
    """Bitstrom: 1 + 8 Bit = Zeichen, 0 + 11 Bit Stelle + 4 Bit (Laenge - 2)."""
    feld = b" " * (N - F) + daten
    ende = len(feld)
    bits: list[str] = []
    r = N - F
    while r < ende:
        fenster = r - (N - F)
        grenze = min(F, ende - r)
        stelle, laenge = 0, 1
        n = 2
        while n <= grenze:
            # Treffer muss vor r anfangen, darf aber in die Vorschau ragen
            i = feld.rfind(feld[r:r + n], fenster, r - 1 + n)
            if i < 0:
                break
            stelle, laenge = i, n
            n += 1
        if laenge <= P:
            bits.append("1" + format(feld[r], "08b"))
            r += 1
        else:
            bits.append("0" + format(stelle & (N - 1), f"0{EI}b") + format(laenge - 2, f"0{EJ}b"))
            r += laenge
    strom = "".join(bits)
    strom += "0" * (-len(strom) % 8)
    return int(strom, 2).to_bytes(len(strom) // 8, "big") if strom else b""


def lzss_entpacken(gepackt: bytes) -> bytes:
    """Derselbe Weg wie im WLAN-Prozessor - zum Gegenpruefen vor dem Senden."""
    strom = "".join(format(b, "08b") for b in gepackt)
    ring = bytearray(b" " * N)
    r = N - F
    aus = bytearray()
    i = 0
    while i < len(strom):
        if strom[i] == "1":
            if i + 9 > len(strom):
                break
            c = int(strom[i + 1:i + 9], 2)
            aus.append(c)
            ring[r] = c
            r = (r + 1) & (N - 1)
            i += 9
        else:
            if i + 1 + EI + EJ > len(strom):
                break
            stelle = int(strom[i + 1:i + 1 + EI], 2)
            laenge = int(strom[i + 1 + EI:i + 1 + EI + EJ], 2) + 2
            for k in range(laenge):
                c = ring[(stelle + k) & (N - 1)]
                aus.append(c)
                ring[r] = c
                r = (r + 1) & (N - 1)
            i += 1 + EI + EJ
    return bytes(aus)


def ota_bauen(binaer: bytes) -> bytes:
    """Wie bin2ota.py von Arduino: Laenge, CRC32, Kennung, Version, Daten."""
    gepackt = lzss_packen(binaer)
    if lzss_entpacken(gepackt) != binaer:
        raise SystemExit("LZSS-Gegenprobe gescheitert - nichts gesendet")
    version = bytes([0, 0, 0, 0, 0, 0, 0, 0x40])          # 0x40 = gepackt
    rumpf = MAGIC_UNOR4WIFI.to_bytes(4, "little") + version + gepackt
    return len(rumpf).to_bytes(4, "little") + (zlib.crc32(rumpf) & 0xFFFFFFFF).to_bytes(4, "little") + rumpf


def fassung_im_sketch() -> str:
    text = (SKETCH / f"{SKETCH.name}.ino").read_text(encoding="utf-8")
    alle = re.findall(r'VERSION\s*=\s*"([^"]+)"', text)
    return next(v for v in alle if not v.endswith(("-test", "-tisch")))


def zustand(host: str, frist: float = 5) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{host}/api/state", timeout=frist) as a:
            return json.load(a)
    except Exception:
        return None


def main() -> int:
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__)
        return 0
    fremd = [a for a in sys.argv[1:] if a.startswith("-") and a not in SCHALTER]
    if fremd:
        print(f"Unbekannt: {' '.join(fremd)} - nichts getan. Hilfe: --help")
        return 2
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if len(args) > 1:
        print("Hoechstens eine Adresse - nichts getan")
        return 2
    host = args[0] if args else HOST
    nur_bauen = "--nur-bauen" in sys.argv

    print("Baue …")
    bau = subprocess.run(
        ["arduino-cli", "compile", "-b", FQBN, "--output-dir", str(BAU), str(SKETCH)],
        capture_output=True, text=True)
    if bau.returncode:
        print(bau.stdout[-2000:], bau.stderr[-2000:])
        return 1
    binaer = (BAU / f"{SKETCH.name}.ino.bin").read_bytes()
    ota = ota_bauen(binaer)
    datei = BAU / HA_DATEI
    datei.write_bytes(ota)
    soll = fassung_im_sketch()
    print(f"Fassung {soll}: {len(binaer)} Byte, als .ota {len(ota)} Byte")
    if nur_bauen:
        print(datei)
        return 0

    vorher = zustand(host)
    if not vorher:
        print(f"{NAME} antwortet nicht unter {host}")
        return 1
    print(f"{NAME} hat {vorher.get('version')}")
    if vorher.get("typ") != TYP and "--trotzdem" not in sys.argv:
        print(f"ABGELEHNT: unter {host} meldet sich \"{vorher.get('name')}\" (typ {vorher.get('typ')!r}), "
              f"gebaut ist das Programm fuer {NAME} (typ {TYP!r}). Nichts aufgespielt. "
              "Wirklich gewollt (Board bekommt eine neue Aufgabe): --trotzdem")
        return 1
    if "update" not in vorher:
        print("Diese Fassung kann kein Funk-Update - einmal per USB aufspielen")
        return 1

    geholt = threading.Event()
    server = None
    if "--vom-rechner" in sys.argv:
        # eigene Adresse in Richtung der Saeule; braucht einen offenen Port in der Firewall
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((host, 80))
        eigene = s.getsockname()[0]
        s.close()

        class Ausgabe(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/signalsaeule.ota":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(ota)))
                self.end_headers()
                self.wfile.write(ota)
                geholt.set()

            def log_message(self, *a):
                pass

        server = http.server.ThreadingHTTPServer((eigene, 0), Ausgabe)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://{eigene}:{server.server_address[1]}/signalsaeule.ota"
    else:
        # ueber SSH nach /config/www (kein sftp auf HA, darum per cat)
        with open(datei, "rb") as f:
            ab = subprocess.run(["ssh", "-o", "BatchMode=yes", HA_SSH, f"cat > /config/www/{HA_DATEI}"], stdin=f)
        if ab.returncode:
            print("Ablegen in Home Assistant gescheitert")
            return 1
        url = f"{HA_URL}/local/{HA_DATEI}"
        with urllib.request.urlopen(url, timeout=10) as a:
            if a.read() != ota:
                print("Home Assistant liefert nicht dieselbe Datei aus")
                return 1
        geholt.set()        # wer sie abholt, sehen wir hier nicht
    print(f"Biete an: {url}")

    # Das runde Display zeigt das Update der Saeule an (Max, 26.12.2026) - wie es das bei der Box von selbst tut.
    # Die Saeule kann es Home Assistant nicht sagen: eine halbe Sekunde nach dem Auftrag antwortet sie nicht mehr.
    def anzeige(an: bool, ok: bool = True) -> None:
        if "--schaltbox" in sys.argv:
            return
        ziel = os.environ.get("ANZEIGE_HOST", "192.168.1.114")
        try:
            urllib.request.urlopen(f"http://{ziel}/saeule/update?an={int(an)}&ok={int(ok)}", timeout=3).read()
        except OSError:
            pass                    # ohne Display geht das Update genauso

    gelungen = False
    try:
        anzeige(True)
        anfrage = urllib.request.Request(f"http://{host}/api/update?url={url}", method="POST", data=b"")
        with urllib.request.urlopen(anfrage, timeout=10) as a:
            print("Säule:", a.read().decode()[:100])
        start = time.time()
        gemeldet = False
        while time.time() - start < 240:
            time.sleep(3)
            if geholt.is_set() and not gemeldet:
                gemeldet = True
                if server:
                    print(f"  Datei abgeholt nach {time.time() - start:.0f} s")
            z = zustand(host, 4)
            if not z:
                continue
            u = z.get("update", {})
            if u.get("stand") == "fehler":
                print(f"GESCHEITERT bei Schritt {u.get('schritt')!r}, Zahl {u.get('code')} - alte Fassung läuft weiter")
                return 1
            if gemeldet and u.get("stand") == "bereit" and z.get("uptime_s", 999) < 200:
                ist = z.get("version")
                if ist == soll:
                    print(f"FERTIG nach {time.time() - start:.0f} s: {NAME} meldet {ist}, Startgrund {z.get('start_grund')!r}")
                    gelungen = True
                    return 0
                print(f"Neu gestartet, aber Fassung {ist} statt {soll}")
                return 1
        print("Zeit abgelaufen - die Säule hat sich nicht mit der neuen Fassung gemeldet")
        return 1
    finally:
        anzeige(False, gelungen)
        if server:
            server.shutdown()
        else:
            subprocess.run(["ssh", "-o", "BatchMode=yes", HA_SSH, f"rm -f /config/www/{HA_DATEI}"])


if __name__ == "__main__":
    sys.exit(main())
