"""Schreibt include/zugang.h aus secrets.ini - vor jedem Bau.

Frueher gingen die Zugangsdaten als -D-Schalter an den Compiler. Ein Kennwort
mit Sonderzeichen kam dabei verstuemmelt an (5.12.2026: ESP32 und Pico kamen
deshalb nie ins WLAN). Als C-Zeichenkette in einer Datei kann nichts verloren
gehen. Die Datei steht nicht im Repo.
"""
import configparser, os
Import("env")  # noqa: F821 - von PlatformIO

ordner = env["PROJECT_DIR"]  # noqa: F821
cp = configparser.RawConfigParser()
cp.read(os.path.join(ordner, "secrets.ini"), encoding="utf-8")
g = lambda k, d="": cp.get("secrets", k, fallback=d).strip()
c = lambda s: '"' + "".join(ch if ch.isalnum() else "\\x%02x\" \"" % b if len(ch.encode()) == 1 and (b := ord(ch)) else ch for ch in s) + '"'
os.makedirs(os.path.join(ordner, "include"), exist_ok=True)
with open(os.path.join(ordner, "include", "zugang.h"), "w", encoding="utf-8") as f:
    f.write("// erzeugt von zugang.py aus secrets.ini - nicht von Hand aendern\n")
    f.write("#define WIFI_SSID %s\n#define WIFI_PASS %s\n" % (c(g("wifi_ssid")), c(g("wifi_pass"))))
    f.write("#define HA_HOST %s\n#define HA_PORT %s\n#define HA_TOKEN %s\n" % (c(g("ha_host")), g("ha_port", "8123") or "8123", c(g("ha_token"))))
