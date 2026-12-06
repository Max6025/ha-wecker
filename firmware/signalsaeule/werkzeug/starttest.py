#!/usr/bin/env python3
"""Startverhalten der Saeule messen: mehrmals neu starten und jedes Mal ablesen.

    ./starttest.py 192.168.1.200        # fuenf Runden
    ./starttest.py 192.168.1.200 8

Je Runde: /api/neustart, dann die Zeit bis zur ersten Antwort, und 15 s spaeter
der Zustand - Fassung, Startgrund, ob die Uhrzeit da ist (sonst kam sie still
hoch), Betriebsart, WLAN-Versuche, Anmeldung bei Home Assistant. Ein Nachweis
gilt nur fuer die Fassung, mit der er gefahren wurde. Vorsicht: jeder Neustart
fuehrt ausserhalb der Nachtruhe das Lauflicht vor.
"""
import json, sys, time, urllib.request

host = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.200"
runden = int(sys.argv[2]) if len(sys.argv) > 2 else 5


def zustand(frist=2.0):
    try:
        with urllib.request.urlopen(f"http://{host}/api/state", timeout=frist) as a:
            return json.load(a)
    except Exception:
        return None


gut = 0
for runde in range(1, runden + 1):
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://{host}/api/neustart", method="POST", data=b""), timeout=5).read()
    except Exception as e:
        print(f"Runde {runde}: Neustart nicht angenommen ({e})")
        continue
    t0 = time.time()
    time.sleep(2)
    d = None
    while time.time() - t0 < 90:
        d = zustand()
        if d and d.get("uptime_s", 999) < 60:
            break
        d = None
        time.sleep(0.5)
    if not d:
        print(f"Runde {runde}: KEINE ANTWORT in 90 s")
        continue
    da = time.time() - t0
    time.sleep(15)
    d = zustand(4) or d
    ok = d.get("stunde", -1) >= 0
    gut += ok
    print(f"Runde {runde}: erreichbar nach {da:4.1f} s | {d.get('version')} {d.get('start_grund')} | "
          f"Stunde {d.get('stunde')} {d.get('modus')}/{d.get('status')} | WLAN-Versuche {d.get('wlan_versuche')} | "
          f"HA {d.get('ha_anmeldung', {}).get('ok')} | Takt {d.get('takt_max_us')} us")
    time.sleep(8)
print(f"{gut} von {runden} Starts mit Uhrzeit")
