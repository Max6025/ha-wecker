"""Zimmersteuerung an der Schaltbox: Taster, Licht, Bettlampe, LEDs - in einem Stueck.

Max am 15.12.2026: "eine Automatisierung ist immer sehr, wenn man was anderes macht, als die Automatisierung
erwartet, funktioniert sie dann nicht. Das moechte ich gerne halt, dass das bei der Integration nicht so passiert."

Bis dahin lag das alles in drei Automationen (Repo ha-dashboard-max, ki-automationen: schaltbox-taster,
bettlampe, bettlampe-ausgleich) und einem Dutzend Helfern. Die Automationen reagierten auf einzelne Ereignisse
und schrieben LEDs und Lampen Schritt fuer Schritt; kam etwas in anderer Reihenfolge, blieb ein Bild stehen.
Hier ist es umgekehrt gebaut:

- **Ein Zustand, daraus das Bild.** Was die LEDs zeigen (`_led_soll`) und was die Bettlampe tut (`_bett`),
  wird bei jedem Anlass neu aus der ganzen Lage gerechnet und nur gesendet, wenn es sich geaendert hat.
  Es gibt keinen Schritt, der "danach wieder aufraeumen" muss.
- **Der Taster wird am Zaehler der Box gelesen**, direkt am Coordinator (kein Umweg ueber Entitaeten):
  kurz, lang, doppelt. Das Loslassen beim Dimmen kommt so ohne Verzug an.
- **Die Merker stehen hier** (Store) und nicht in Helfern. Was Geraete noch als Helfer lesen (die Sperre
  und die Dimm-Richtung: Rundanzeige und Box fragen sie ab), wird dorthin gespiegelt (`spiegel`).

Was die Steuerung nicht selbst macht: "alles an" und "alles aus" am Arbeitsplatz bleiben die zwei Skripte
(PC hochfahren, herunterfahren) - sie werden nur gestartet und abgebrochen.

Eingerichtet wird ueber die Optionen des Box-Eintrags (`zimmer`: Entitaeten, siehe VORGABE). Ohne diese
Option gibt es die Steuerung nicht. Sie arbeitet nur, solange der Schalter "Zimmersteuerung" an ist -
aus heisst: sie liest mit und tut nichts.

**Hauptschalter und Not-Aus nie vortaeuschen**: der Aus-Ablauf faehrt den PC herunter.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Callable

import voluptuous as vol
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import color as color_util, dt as dt_util

from .box import KABEL_FARBEN
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CONF_ZIMMER = "zimmer"

FARBEN = ("rot", "orange", "gelb", "gruen", "tuerkis", "cyan", "blau", "violett", "pink", "magenta", "weiss", "warmweiss")

BILDER = ("fest", "blinkt", "atmet")
FARBE, FARBE_WECKER = "<farbe>", "<farbe oder bunt>"       # ein Name aus FARBEN oder eine eigene als rrggbb
_HEX = re.compile(r"[0-9a-f]{6}")

# Was sich einstellen laesst. Entitaeten haben keine Vorgabe: fehlt eine, faellt nur ihr Teil aus.
VORGABE: dict[str, Any] = {
    # Zeiten des Tasters
    "lang_s": 0.6,              # so lange halten = lang
    "doppel_s": 0.4,            # zweiter Druck innerhalb dieser Zeit = Doppeldruck
    # Dimmen: Home Assistant faehrt die Rampe selbst (Light.Set mit Uebergangszeit), siehe _dimmen
    "dimm_rate": 9.9,           # Prozent je Sekunde
    "dimm_halt_s": 0.5,         # kuerzeste Uebergangszeit, die der Dimmer annimmt
    "bett_takt_s": 0.15,        # so oft bekommt die Bettlampe beim Dimmen einen neuen Wert
    "bett_dimm_s": 2.0,         # so lange dimmt sie zu einer neuen Helligkeit hin (0 = springen), siehe _bett_stellen
    # Bettlampe
    "szene_lava": "ZDP Trio", "szene_abfahrt": "Uranus", "szene_wolken": "Sky", "szene_nacht": "Starry Sky",
    "warmweiss_k": 2700, "wecker_hell": 80, "nach_wecker_hell": 50, "start_hell": 10, "wolken_hell": 1,
    "licht_k": 4000,            # Farbtemperatur, wenn sie als Licht mitleuchtet (beim Arbeiten, am Tag)
    "bett_tag_licht": True,     # am Tag (Sonne ueber dem Horizont) Licht statt Szene
    "nacht_hell": 30, "rote_reihen": [9, 10, 11], "nachlauf_s": 120,
    # Abend (Max am 16.12.2026): ab dieser Uhrzeit geht in der gemuetlichen Stufe (Automatik an, nicht am PC) das
    # Hauptlicht ganz aus, die Bettlampe zeigt eine eigene Szene etwas heller, die Dosen aus "abend_aus"
    # (Signalsaeule) gehen aus. Gilt bis "abend_bis" Uhr frueh.
    "abend": True, "abend_ab": 21, "abend_bis": 4, "szene_abend": "Dreamland", "abend_hell": 70,
    # Nacht (fuer Bettlampe am Taster und die Lade-Erinnerung)
    "nacht_von": 20, "nacht_bis": 6, "handy_schwelle": 30, "handy_max_s": 600,
    # LEDs im Taster: was sie bei eingeschalteter Helligkeits-Automatik zeigen ("an", "aus", "blinkt")
    "led_gruen_automatik": "an",     # Start-LED (gruen); ohne Automatik leuchtet sie, solange das Licht an ist
    "led_blau_automatik": "an",      # Not-Aus-LED (blau)
    "led_gruen_licht": True,         # Start-LED leuchtet, solange das Licht an ist
    "led_blau_pc": True,             # blaue LED erinnert: Licht aus, aber der PC laeuft noch
    "led_bestaetigung": True,        # Flackern der Start-LED beim Umschalten der Automatik
    "doppeldruck": "automatik",      # was ein Doppeldruck tut: "automatik" umschalten oder "nichts"
    # Farbsystem der RGB-LED im Not-Aus (Box ab 1.16.0: mischt, dimmt, atmet, Verlaeufe; Max am 16.12.2026).
    # Rot = wichtig, Gelb/Orange = mittel, Pink zeigt die Box selbst im Anlauf. Die Bewegung sagt, wie dringend:
    # blinken = jetzt handeln, atmen = Hinweis, Verlauf/fest = alles in Ordnung.
    "farbe_wichtig": "rot",          # Not-Aus: steckt = blinkt, noch gesperrt = atmet
    "farbe_hinweis": "gelb",         # Garagentor offen: atmet
    "farbe_handy": "orange",         # Handy nachts nicht am Ladegeraet: beide LEDs im Wechsel
    "farbe_automatik": "orange",     # Automatik, gemuetliche Stufe: gleitet langsam zwischen dieser ...
    "farbe_automatik2": "violett",   # ... und dieser Farbe
    "farbe_arbeit": "weiss",         # Automatik, Arbeitslicht: fest
    "farbe_erinnerung": "tuerkis",   # Licht aus, aber der PC laeuft noch: atmet langsam
    "farbe_wecker": "bunt",          # es klingelt: kraeftige Farben der Reihe nach
    # Wie sie dabei leuchtet: "fest", "blinkt", "atmet" - bei der gemuetlichen Stufe auch "verlauf"
    "bild_arbeit": "fest", "bild_automatik": "verlauf", "bild_erinnerung": "atmet", "bild_hinweis": "atmet",
    "bild_wichtig": "atmet",         # Not-Aus heraus, aber noch gesperrt (solange er steckt, blinkt sie immer)
    "led_licht": True,               # Licht an ohne Automatik: sie leuchtet in dieser Farbe, so hell wie das Licht
    "farbe_licht": "warmweiss",      # (nie ganz dunkel: 1 % Licht sind noch 20 % an der LED)
    "led_hell_tag": 100,             # Helligkeit der RGB-LED am Tag ...
    "led_hell_nacht": 15,            # ... und in der Nacht (nacht_von bis nacht_bis)
    "led_garage": True,              # gelb, solange das Garagentor offen ist
    "garage_offen": "off",           # dieser Zustand der Entitaet "garage" heisst: Tor offen
    # Garage schliessen am Starttaster (Max am 17.12.2026): Steht die Meldung "Garage ist ... offen" an, tut der
    # Taster nur noch eines - ein Impuls ans Tor. Ist es nach "garage_warte_s" nicht zu (der Antrieb bleibt gern
    # stehen und faehrt beim naechsten Impuls erst wieder hoch), heisst die Meldung "immer noch offen", und jeder
    # weitere Druck gibt wieder einen Impuls. Ob das Tor zu ist, sagt allein der Magnetschalter ("garage").
    # Chill-Pause (Max am 17.12.2026, Knopf in der Leiste am PC): "Chill" = Abendmodus oder die gemuetliche Stufe
    # der Lichtautomatik. Der Knopf setzt beides fuer "chill_pause_s" aus (Arbeitslicht an, Hauptlicht statt
    # Abendszene); ein zweiter Druck oder das Ende der Zeit bringt es zurueck.
    "chill_pause_s": 300,
    # Musikmodus (Max am 27.12.2026, Knopf am Dashboard): Hauptlicht aus, die Bettlampe gehoert Max allein (er
    # stellt ihren Musikmodus in der Govee-App) - die Steuerung fasst sie nicht an. Beide LEDs der Box wechseln
    # bunt im festen Takt "musik_takt_ms" (nicht der echte Rhythmus des Liedes).
    "musik_takt_ms": 500,
    # Abwesend (Max am 30.12.2026, "ich bin die naechsten Tage nicht da"): solange der Schalter "Abwesend" an ist,
    # reagiert die Steuerung auf nichts - kein Taster der Box, kein Wecker, kein Timer, keine Bettlampe, kein
    # Abendmodus. Die Helligkeits-Automatik geht aus. Beide RGB-LEDs schwellen im Gleichschritt von aus bis voll an
    # und fallen hart zurueck, abwechselnd weiss und rot ("abwesend_periode_ms" je Durchgang). Der Wandtaster wird
    # abgekoppelt ("abwesend_taster" = input_select, bekommt "abwesend_taster_modus") und schaltet nichts; erst
    # "abwesend_drucke" Druecke binnen "abwesend_drucke_s" beenden den Modus. Von "abwesend_vor_min" vor
    # Sonnenuntergang bis "abwesend_nach_min" nach Sonnenaufgang ist der Wandtaster ein normaler Taster
    # ("abwesend_licht"); am Ende der Zeit geht das Hauptlicht aus. Bettlampe und Saeulen-Dosen bleiben aus.
    "abwesend_farbe": "weiss", "abwesend_farbe2": "rot", "abwesend_periode_ms": 2000,
    "abwesend_taster": "", "abwesend_taster_modus": "weiterleiten",
    "abwesend_drucke": 3, "abwesend_drucke_s": 3.0,
    "abwesend_licht": True, "abwesend_vor_min": 60, "abwesend_nach_min": 60,
    # Wandtaster am Abend (26.12.2026): Max kam ins dunkle Zimmer, drueckte den Wandtaster - das Hauptlicht ging an
    # und sofort wieder aus (Abendmodus), "ich sehe ja nichts". Er waehlte: der Wandtaster setzt den Abendmodus
    # fuer diese Zeit aus, es gibt so lange normales Licht, erst danach uebernimmt die Bettlampe.
    "wand_pause_s": 180,
    # Hauptschalter aus am Abend (Max am 17.12.2026): Schreibtisch, Saeule ("abend_aus") und Hauptlicht aus, die
    # Bettlampe bleibt als ruhiges, warmes Licht auf "nachtlicht_hell" an - keine Szene. Der PC faehrt erst nach
    # "nacht_pc_frist_s" herunter, ohne vorher in den Standby zu gehen. Am Starttaster danach: kurz = Bettlampe
    # aus/an, lang = Hauptlicht an (dann kurz = Hauptlicht und Bettlampe aus). Solange die Bettlampe so leuchtet,
    # zeigt der Starttaster "farbe_nachtlicht" fest mit "nachtlicht_led" Prozent.
    # Vor dem Wecker (Max am 17.12.2026): "wecker_vor_s" vor der naechsten Weckzeit ("wecker_zeit", Zeitstempel-
    # Sensor) gehen die Dosen aus "wecker_an" an - die Signalsaeule, die am Abend ausgeschaltet wurde.
    "wecker_zeit": "", "wecker_an": [], "wecker_vor_s": 300,
    # Vor der Abfahrt (Max am 18.12.2026): die Bettlampe leuchtet wie sonst als Licht; ihre Segmente werden in den
    # "abfahrt_vor_s" vor der Abfahrt ("abfahrt_zeit", Zeitstempel-Sensor) eines nach dem anderen hellrot, von
    # unten nach oben - das letzte genau zur Abfahrtszeit. "abfahrt_unten" = welches Segment unten sitzt (1 oder
    # das letzte).
    "abfahrt_zeit": "", "abfahrt_vor_s": 10800, "abfahrt_farbe": [255, 40, 25], "abfahrt_unten": 1,
    "nacht_ablauf": True, "nachtlicht_hell": 5, "nacht_pc_frist_s": 120,
    "farbe_nachtlicht": "tuerkis", "nachtlicht_led": 30,
    "vorstufe_zahl": "",             # Zahl (Minuten) der Lichtautomatik: so lange halbe Helligkeit, ehe der Abend kommt
    "arbeitslicht_automation": "",   # rechnet nach der Pause neu, ob Arbeitslicht gilt (sonst: aus)
    "garage_taste": True,
    "garage_tor": "",                # cover-Entitaet des Tors
    "garage_meldung": "",            # Text-Helfer, in dem die Meldung steht
    "garage_text": "Garage ",        # so beginnt die Meldung
    "garage_warte_s": 60,
    "garage_prell_s": 3,             # so lange nach einem Impuls zaehlt kein weiterer Druck
    "spiegel": {},
}

# Was sich im Betrieb verstellen laesst (Aktion zimmer_einstellen, Programm "Zimmer-Einstellungen"):
# Name -> (Art, kleinster, groesster Wert) bzw. die erlaubten Worte
EINSTELLBAR: dict[str, Any] = {
    "lang_s": (float, 0.3, 2.0), "doppel_s": (float, 0.2, 1.0), "dimm_rate": (float, 3.0, 40.0),
    "bett_dimm_s": (float, 0.0, 10.0),
    "szene_lava": str, "szene_abfahrt": str, "szene_wolken": str, "szene_nacht": str,
    "abend": bool, "abend_ab": (int, 0, 23), "abend_bis": (int, 0, 23), "szene_abend": str, "abend_hell": (int, 1, 100),
    "warmweiss_k": (int, 2000, 6500), "wecker_hell": (int, 1, 100), "nach_wecker_hell": (int, 1, 100),
    "start_hell": (int, 1, 100), "wolken_hell": (int, 1, 100), "nacht_hell": (int, 1, 100),
    "nachlauf_s": (int, 0, 1800), "nacht_von": (int, 0, 23), "nacht_bis": (int, 0, 23),
    "handy_schwelle": (int, 0, 100), "handy_max_s": (int, 30, 3600),
    "led_gruen_automatik": ("an", "aus", "blinkt"), "led_blau_automatik": ("an", "aus", "blinkt"),
    "licht_k": (int, 2000, 6500), "bett_tag_licht": bool,
    "led_gruen_licht": bool, "led_blau_pc": bool, "led_bestaetigung": bool, "led_garage": bool,
    "abfahrt_vor_s": (int, 600, 43200), "abfahrt_unten": (int, 1, 99),
    "wecker_vor_s": (int, 0, 3600), "nacht_ablauf": bool, "nachtlicht_hell": (int, 1, 100), "nacht_pc_frist_s": (int, 0, 1800),
    "farbe_nachtlicht": FARBE, "nachtlicht_led": (int, 2, 100),
    "abwesend_periode_ms": (int, 500, 20000), "abwesend_farbe": FARBE, "abwesend_farbe2": FARBE,
    "abwesend_taster": str, "abwesend_licht": bool, "abwesend_vor_min": (int, 0, 600), "abwesend_nach_min": (int, 0, 600),
    "chill_pause_s": (int, 30, 3600), "musik_takt_ms": (int, 200, 2000), "wand_pause_s": (int, 0, 1800), "garage_taste": bool, "garage_warte_s": (int, 20, 600),
    "farbe_wichtig": FARBE, "farbe_hinweis": FARBE, "farbe_handy": FARBE, "farbe_automatik": FARBE,
    "farbe_automatik2": FARBE, "farbe_arbeit": FARBE, "farbe_erinnerung": FARBE, "farbe_wecker": FARBE_WECKER,
    "bild_arbeit": BILDER, "bild_automatik": BILDER + ("verlauf",), "bild_erinnerung": BILDER, "bild_hinweis": BILDER,
    "bild_wichtig": BILDER, "led_licht": bool, "farbe_licht": FARBE,
    "led_hell_tag": (int, 1, 100), "led_hell_nacht": (int, 1, 100),
    "doppeldruck": ("automatik", "nichts"),
    "anteil": (int, 0, 100), "auto_hell": (int, 1, 100),
}
LED_BLINKT_MS = 1000

LED_START = "start"
LED_NOTHALT = "nothalt"
LED_ALLE = "alle"

WECKER_AUS = "aus"
WECKER_KLINGELT = "klingelt"
WECKER_LOESEN = "loesen"

# Was ueber einen Neustart von Home Assistant hinweg gilt
MERKER = ("aktiv", "uebernommen", "einstellungen", "sperre", "wecker", "hoch", "handy", "nach_wecker", "nacht_szene", "bett_taster",
          "bett_stand", "ausgleich", "anteil", "auto_hell", "wand_weg", "abend", "musik", "musik_licht_war",
          "abwesend", "abwesend_war", "abwesend_licht_soll")
WAND_FRIST_S = 4.0          # so kurz nach dem Druck am Wandtaster muss das Licht ausgehen, damit es als "alles aus" gilt


def _stunde() -> float:
    """Die Uhrzeit als Stunde mit Bruchteil (eigene Funktion, damit Tests sie stellen koennen)."""
    t = dt_util.now()
    return t.hour + t.minute / 60


def _jetzt() -> float:
    """Die Uhr der Steuerung (in Tests von Hand gestellt)."""
    return time.monotonic()


def _pct(zustand) -> int:
    """Helligkeit einer Leuchte in Prozent (0, wenn sie aus ist oder nichts nennt)."""
    if zustand is None or zustand.state != "on":
        return 0
    try:
        return max(1, round(int(zustand.attributes.get("brightness") or 0) / 2.55))
    except (TypeError, ValueError):
        return 0


class Zimmer:
    """Die Steuerung fuer ein Zimmer an einer Schaltbox."""

    def __init__(self, hass: HomeAssistant, box, cfg: dict[str, Any]) -> None:
        self.hass = hass
        self.box = box
        self.cfg: dict[str, Any] = {**VORGABE, **cfg}
        self._store: Store = Store(hass, 1, f"{DOMAIN}.zimmer.{box.entry.entry_id}")
        # --- Merker (im Store) ---
        self.aktiv = False
        self.einstellungen: dict[str, Any] = {}      # was im Betrieb verstellt wurde (geht vor Optionen und Vorgabe)
        self.uebernommen = False         # der Stand der alten Helfer ist einmal geholt
        self.sperre = False              # Not-Aus ausgeloest: der Hauptschalter schaltet nichts ein
        self.wecker = WECKER_AUS         # aus / klingelt / loesen (Not-Aus hat den Wecker beendet und steckt noch)
        self.hoch = True                 # Richtung des naechsten Dimmens
        self.handy = False               # Lade-Erinnerung laeuft
        self.nach_wecker = False         # Bettlampe brennt nach dem Wecker weiter
        self.nacht_szene = False         # Bettlampe am Taster eingeschaltet (abends, alles aus)
        self.bett_taster = False         # Hauptlicht am Starttaster ausgeschaltet: Bettlampe bleibt gedimmt
        self.bett_stand = ""             # was die Bettlampe zuletzt bekam ("lava:84", "hand:lava", "aus" ...)
        self.ausgleich = 0               # um so viel Prozent steht das Hauptlicht hoeher, weil die Bettlampe fehlt
        self.anteil = 20                 # Anteil der Bettlampe am Raumlicht (Prozent ihrer Helligkeit)
        self.auto_hell = 50              # Mindesthelligkeit der Bettlampe bei Helligkeits-Automatik
        self.abend = False               # Abendmodus laeuft: Hauptlicht aus, Bettlampe in der Abendszene
        self.musik = False               # Musikmodus: Hauptlicht aus, Bettlampe wird nicht angefasst, LEDs bunt
        self.musik_licht_war = False     # das Licht (oder der Abendmodus) war an, als der Musikmodus begann
        self.abwesend = False            # Max ist nicht da: die Steuerung reagiert auf nichts (siehe VORGABE)
        self.abwesend_war: dict[str, Any] = {}   # was beim Einschalten galt (Automatik, Modus des Wandtasters)
        self.abwesend_licht_soll: bool | None = None   # so wurde das Hauptlicht zuletzt nach der Sonne gestellt
        self._abwesend_drucke: list[float] = []  # Zeitpunkte der letzten Druecke am Wandtaster
        self._abwesend_frei_um = -1000.0         # wann die Box zuletzt aus ihrem Anlauf freigegeben wurde
        self.wand_weg: list[str] | None = None   # am Wandtaster ausgeschaltet: diese Dosen waren an (None = nicht aktiv)
        # --- fluechtig ---
        self._lage: dict[str, tuple[bool, int]] = {}      # letzte bekannte Stellung der Box-Eingaenge
        self._box_war_da = False
        self._lauf_s: float | None = None
        self._gemeldet_um = 0.0
        self._taste: dict[str, Any] | None = None          # der Druck, der gerade laeuft
        self._lang_timer: CALLBACK_TYPE | None = None
        self._kurz_timer: CALLBACK_TYPE | None = None
        self._schlucken_bis = 0.0
        self._doppel_um = 0.0
        self._los: asyncio.Event | None = None
        self._los_um = 0.0
        self._dimm_live: int | None = None   # beim Dimmen: wo das Licht gerade ist (fuer die RGB-LED)
        self._dimmt = False
        self._dimmwert: asyncio.Future | None = None
        self._meldung_bis = 0.0
        self._abfahrt_rot = -1               # so viele Segmente der Bettlampe sind gerade rot (-1 = unbekannt)
        self._vor_wecker_fuer = ""           # fuer diese Weckzeit sind die Dosen schon eingeschaltet
        self.chill_bis = 0.0                 # bis dahin (Uhrzeit, time.time) ist der Chill-Modus ausgesetzt
        self._chill_abend = False
        self._chill_war: tuple | None = None
        self.garage_stand = ""               # "", "schliesst" (Impuls gegeben, Frist laeuft), "noch_offen"
        self._garage_um = 0.0
        self._overlay: tuple[str, int] | None = None       # (Name, Takt) - kurzes Bild an der Start-LED
        self._overlay_timer: CALLBACK_TYPE | None = None
        self._led_gesendet: dict[str, tuple] = {}
        self._led_laeuft = False
        self._led_nochmal = False
        self._led_timer: CALLBACK_TYPE | None = None
        self._licht_aus_um: float | None = None
        self._wand_um = 0.0                     # letzter einfacher Druck am Wandtaster
        self._abend_zeit_war = False            # war beim letzten Blick schon Abend? (fuer den Uebergang um 21 Uhr)
        self._arbeit_war = False
        self._haupt_aus_um: float | None = None
        self._sperre_aus_um: float | None = None
        self._bett_hell = 0
        self._bett_ruhe_bis = 0.0
        self._bett_rampe_nr = 0                      # zaehlt jede Stellung der Bettlampe; eine aeltere Rampe hoert auf
        self._vorschau = False                  # eine Szene wird gerade zur Probe gezeigt
        self._zeitgeber: dict[str, CALLBACK_TYPE] = {}
        self._ab: list[CALLBACK_TYPE] = []
        self._hoerer: list[Callable[[], None]] = []
        self._aufgaben: set[asyncio.Task] = set()
        self.protokoll: list[str] = []

    # ------------------------------------------------------------------ Aufbau und Abbau

    async def async_start(self) -> None:
        alt = await self._store.async_load() or {}
        for k in MERKER:
            if k in alt:
                setattr(self, k, alt[k])
        self.cfg.update({k: v for k, v in self.einstellungen.items() if k in EINSTELLBAR and k not in ("anteil", "auto_hell")})
        self._lage_lesen()
        self._box_war_da = self._box_gilt()
        if self.abwesend:
            self.abwesend_licht_soll = None          # nach einem Neustart den Wandtaster neu stellen
        self._ab.append(self.box.async_add_listener(self._box_gemeldet))
        folgen = {
            "licht": self._licht_gemeldet, "bettlampe": self._bettlampe_gemeldet,
            "automatik": self._automatik_gemeldet, "klingelt": self._klingeln_gemeldet,
            "timer": self._klingeln_gemeldet, "auto_drin": self._auto_gemeldet,
            "dimmwert": self._dimmwert_gemeldet, "demo": self._demo_gemeldet,
        }
        for key, ruf in folgen.items():
            if eid := self.cfg.get(key):
                self._ab.append(async_track_state_change_event(self.hass, [eid], ruf))
        # alles, was nur die Lage aendert: neu rechnen
        rest = [self.cfg[k] for k in ("pc", "pc_status", "arbeitslicht", "fenster", "abfahrt_zeit", "skript_aus",
                                      "handy_stecker", "handy_akku", "garage") if self.cfg.get(k)] + ["sun.sun"]
        if rest:
            self._ab.append(async_track_state_change_event(self.hass, rest, self._lage_gemeldet))
        wand = [e for e in (self.cfg.get("wandtaster") or []) if isinstance(e, str)]
        if wand:
            self._ab.append(async_track_state_change_event(self.hass, wand, self._wand_gemeldet))
        if st := self._st("bettlampe"):
            self._bett_hell = _pct(st)

        @callback
        def _zur_stunde(_jetzt) -> None:
            self._led_stellen()                      # Tag/Nacht wechselt: die Box erfaehrt es mit dem LED-Befehl

        self._ab.append(async_track_time_change(self.hass, _zur_stunde, minute=0, second=5))
        self._abend_zeit_war = self.abend_zeit
        self._arbeit_war = self._ist("arbeitslicht")
        self._ab.append(async_track_time_change(self.hass, self._abend_minute, second=20))
        self._aufraeumen_nach_start()
        self._neu(bett_neu=True)

    async def async_stop(self) -> None:
        for ab in self._ab:
            ab()
        self._ab.clear()
        for ab in (self._lang_timer, self._kurz_timer, self._overlay_timer, self._led_timer, *self._zeitgeber.values()):
            if ab:
                ab()
        self._zeitgeber.clear()
        for a in list(self._aufgaben):
            a.cancel()
        await self._store.async_save(self._daten())

    def _daten(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in MERKER}

    def _merken(self) -> None:
        self._store.async_delay_save(self._daten, 2)
        for h in list(self._hoerer):
            h()

    def hoeren(self, ruf: Callable[[], None]) -> CALLBACK_TYPE:
        self._hoerer.append(ruf)
        return lambda: self._hoerer.remove(ruf)

    def _notiz(self, text: str) -> None:
        self.protokoll = [f"{dt_util.now().strftime('%H:%M:%S')} {text}", *self.protokoll][:25]
        _LOGGER.debug("Zimmer: %s", text)

    def _los_damit(self, coro, lang: bool = False) -> None:
        """Etwas nebenher laufen lassen. lang = es wartet auf den Menschen (Dimmen): Home Assistant
        soll darauf nicht warten (Abbau, Tests mit async_block_till_done)."""
        if lang:
            aufgabe = self.box.entry.async_create_background_task(self.hass, coro, f"{DOMAIN}_zimmer")
        else:
            aufgabe = self.hass.async_create_task(coro)
        self._aufgaben.add(aufgabe)
        aufgabe.add_done_callback(self._aufgaben.discard)

    def _spaeter(self, name: str, sekunden: float, ruf: Callable[[], None]) -> None:
        """Ein benannter Zeitgeber - ein neuer mit demselben Namen ersetzt den alten."""
        if alt := self._zeitgeber.pop(name, None):
            alt()

        @callback
        def _faellig(_jetzt) -> None:
            self._zeitgeber.pop(name, None)
            ruf()

        self._zeitgeber[name] = async_call_later(self.hass, sekunden, _faellig)

    def _spaeter_weg(self, name: str) -> None:
        if alt := self._zeitgeber.pop(name, None):
            alt()

    async def async_aktiv(self, an: bool) -> None:
        """Die Steuerung ein- oder ausschalten. Aus = sie liest mit und tut nichts."""
        if an and not self.uebernommen:
            # Umstieg von den Automationen: einmal den Stand ihrer Helfer holen (Option "helfer")
            self.uebernommen = True
            if self.cfg.get("helfer"):
                await self.async_uebernehmen(self.cfg["helfer"])
        self.aktiv = bool(an)
        self._notiz("Steuerung " + ("ein" if an else "aus"))
        self._led_gesendet.clear()
        self._merken()
        if an:
            self._neu(bett_neu=True)

    async def async_uebernehmen(self, helfer: dict[str, str]) -> dict[str, Any]:
        """Den Stand aus den alten Helfern holen (einmal, beim Umstieg von den Automationen)."""
        def an(key: str) -> bool | None:
            st = self.hass.states.get(helfer.get(key, ""))
            return None if st is None or st.state not in ("on", "off") else st.state == "on"

        for key in ("sperre", "hoch", "handy", "nach_wecker", "nacht_szene", "bett_taster"):
            if (w := an(key)) is not None:
                setattr(self, key, w)
        for key, typ in (("wecker", str), ("bett_stand", str), ("anteil", float), ("auto_hell", float), ("ausgleich", float)):
            st = self.hass.states.get(helfer.get(key, ""))
            if st is None or st.state in ("unknown", "unavailable"):
                continue
            try:
                setattr(self, key, st.state if typ is str else int(float(st.state)))
            except ValueError:
                pass
        if self.wecker not in (WECKER_AUS, WECKER_KLINGELT, WECKER_LOESEN):
            self.wecker = WECKER_AUS
        self._merken()
        return self._daten()

    # ------------------------------------------------------------------ Lage lesen

    def _st(self, key: str):
        eid = self.cfg.get(key)
        return self.hass.states.get(eid) if eid else None

    def _ist(self, key: str, wert: str = "on") -> bool:
        st = self._st(key)
        return st is not None and st.state == wert

    @property
    def licht_an(self) -> bool:
        return self._ist("licht")

    @property
    def licht_pct(self) -> int:
        return _pct(self._st("licht"))

    @property
    def automatik(self) -> bool:
        return self._ist("automatik")

    @property
    def klingelt(self) -> bool:
        return self._ist("klingelt") or self._ist("timer")

    @property
    def demo(self) -> bool:
        return self._ist("demo")

    @property
    def haupt(self) -> bool:
        return self._lage.get("hauptschalter", (False, 0))[0]

    @property
    def notaus(self) -> bool:
        return self._lage.get("nothalt", (False, 0))[0]

    @property
    def nacht(self) -> bool:
        h = dt_util.now().hour
        return h >= self.cfg["nacht_von"] or h < self.cfg["nacht_bis"]

    @property
    def abend_zeit(self) -> bool:
        if not self.cfg["abend"]:
            return False
        h, ab, bis = _stunde(), self.cfg["abend_ab"], self.cfg["abend_bis"]
        return (ab <= h or h < bis) if ab > bis else ab <= h < bis

    @property
    def spaet(self) -> bool:
        """Abend oder Nacht: dann gilt nach "Hauptschalter aus" der Ablauf mit dem Nachtlicht am Bett."""
        return self.nacht or self.abend_zeit

    @property
    def tag(self) -> bool:
        st = self.hass.states.get("sun.sun")
        return st is not None and st.state == "above_horizon"

    @property
    def aus_laeuft(self) -> bool:
        return self._ist("skript_aus")

    @property
    def pc_an(self) -> bool:
        st = self._st("pc_status")
        return self._ist("pc") and (st is None or st.state not in ("aus", "herunterfahren"))

    @property
    def meldung(self) -> bool:
        """Eine Meldung der Box ist offen (oder eben quittiert): Start quittiert dann nur."""
        q = getattr(self.box, "quittung", None)
        if q is not None and q.anzahl:
            self._meldung_bis = _jetzt() + 3
            return True
        return _jetzt() < self._meldung_bis

    @property
    def erinnerung(self) -> bool:
        """Das Licht ist aus und der PC laeuft noch (blaue LED, wenn so eingestellt)."""
        if self.licht_an or not self.cfg["led_blau_pc"]:
            return False
        seit = None if self._licht_aus_um is None else _jetzt() - self._licht_aus_um
        return self.pc_an and not self.aus_laeuft and (seit is None or seit >= 2)

    @property
    def garage_offen(self) -> bool:
        return bool(self.cfg["led_garage"]) and bool(self.cfg.get("garage")) and self._ist("garage", self.cfg["garage_offen"])

    @property
    def chill(self) -> bool:
        """Abendmodus oder gemuetliche Stufe (Automatik an, Licht an, kein Arbeitslicht)."""
        return bool(self.abend or (self.automatik and self.licht_an and self.cfg.get("arbeitslicht")
                                   and not self._ist("arbeitslicht")))

    @property
    def chill_knopf_da(self) -> bool:
        """Der Knopf am PC ist zu sehen: Chill laeuft oder ruht - und die ganze Abendzeit ueber, auch wenn am PC
        oder bei offener Druckertuer gerade das normale Licht gilt (Max am 17.12.2026)."""
        return bool(self.chill or self.chill_pause or self.abend_zeit)

    @property
    def chill_pause(self) -> bool:
        return self.chill_bis > time.time()

    def chill_knopf(self, dauer_s: float | None = None) -> str:
        """Der Knopf am PC: Chill aussetzen - oder, laeuft die Pause schon, gleich wieder einschalten."""
        if self.chill_pause:
            self._chill_ende("Knopf")
            return "an"
        if not self._tut_was() or not (self.chill or self.abend_zeit):
            return "nichts"
        dauer_s = float(dauer_s or self.cfg["chill_pause_s"])
        self.chill_bis = time.time() + dauer_s
        self._chill_abend = bool(self.abend)
        self._notiz(f"Chill-Pause fuer {round(dauer_s)} s" + (" (Abendmodus)" if self.abend else " (gemuetliche Stufe)" if self.chill else " (normales Licht)"))
        if self.abend:
            self._abend_ende("Chill-Pause")
            if not self.licht_an and (licht := self.cfg.get("licht")):
                self._ruf("light", "turn_on", {"entity_id": licht, "transition": 1})
        self._chill_arbeit()
        self._spaeter("chill", dauer_s, lambda: self._chill_ende("Zeit um"))
        self._merken()
        self._neu()
        return "pause"

    def _chill_arbeit(self) -> None:
        """In der Pause gilt Arbeitslicht - auch wenn die PC-Erkennung es zwischendurch wieder ausschaltet."""
        if self.chill_pause and (eid := self.cfg.get("arbeitslicht")) and not self._ist("arbeitslicht"):
            self._ruf(eid.split(".")[0], "turn_on", {"entity_id": eid})

    def _chill_ende(self, anlass: str) -> None:
        self.chill_bis = 0.0
        self._spaeter_weg("chill")
        self._notiz(f"Chill-Pause vorbei ({anlass})")
        if auto := self.cfg.get("arbeitslicht_automation"):
            self._ruf("automation", "trigger", {"entity_id": auto, "skip_condition": False})
        elif eid := self.cfg.get("arbeitslicht"):
            self._ruf(eid.split(".")[0], "turn_off", {"entity_id": eid})
        if self._abend_gilt() and (self._chill_abend or self.licht_an):
            self._abend_beginnen("Chill-Pause vorbei")
        self._merken()
        self._neu()

    @property
    def _tor_offen(self) -> bool:
        return bool(self.cfg.get("garage")) and self._ist("garage", self.cfg["garage_offen"])

    @property
    def garage_meldung(self) -> bool:
        """Die Meldung "Garage ist offen" steht an: der Starttaster schliesst dann nur das Tor."""
        if not (self.cfg["garage_taste"] and self.cfg.get("garage_tor") and self._tor_offen):
            return False
        if self.garage_stand:
            return True
        st = self._st("garage_meldung")
        return st is not None and st.state.startswith(self.cfg["garage_text"])

    def _garage_schliessen(self) -> None:
        jetzt = _jetzt()
        if jetzt < self._garage_um + self.cfg["garage_prell_s"]:
            return
        self._garage_um = jetzt
        self._notiz("Start: Impuls ans Garagentor" + (" (erneut)" if self.garage_stand else ""))
        self._ruf("cover", "close_cover", {"entity_id": self.cfg["garage_tor"]})
        self.garage_stand = "schliesst"
        self._spaeter("garage", self.cfg["garage_warte_s"], self._garage_frist)
        self._merken()

    def _garage_frist(self) -> None:
        if self._tor_offen:
            self._notiz("Garage: nach der Frist immer noch offen")
            self.garage_stand = "noch_offen"
        else:
            self.garage_stand = ""
        self._merken()

    def _garage_pruefen(self) -> None:
        if self.garage_stand and not self._tor_offen:
            self._notiz("Garage: Tor ist zu")
            self.garage_stand = ""
            self._spaeter_weg("garage")
            self._merken()

    def _handy_leer(self) -> bool:
        stecker, akku = self._st("handy_stecker"), self._st("handy_akku")
        if stecker is None or akku is None or stecker.state != "none":
            return False
        try:
            return float(akku.state) < self.cfg["handy_schwelle"]
        except ValueError:
            return False

    def _box_gilt(self) -> bool:
        return bool(self.box.last_update_success and self.box.data and not self.box.im_anlauf)

    def _lage_lesen(self) -> None:
        for e in self.box.eingaenge():
            self._lage[e["key"]] = (bool(e.get("an")), int(e.get("zaehler") or 0))
        self._lauf_s = (self.box.data or {}).get("uptime_s")

    def attribute(self) -> dict[str, Any]:
        return {**self._daten(), "abwesend_licht_zeit": self._abwesend_licht_zeit() if self.abwesend else None, "garage_stand": self.garage_stand, "chill": self.chill, "chill_knopf": self.chill_knopf_da,
                "chill_pause_bis": round(self.chill_bis, 1) if self.chill_pause else 0, "einstellungen": self.einstellungen_lesen(), "bettlampe_modus": self._bett_modus(), "erinnerung": self.erinnerung,
                "led": {k: list(v) for k, v in self._led_soll().items()}, "protokoll": self.protokoll[:12]}

    # ------------------------------------------------------------------ Anlaesse

    def _tut_was(self) -> bool:
        # Auch im Demo-Modus: alles reagiert wie immer, nur PC und Schreibtisch bleiben (siehe _skript)
        return self.aktiv and not self.abwesend

    @callback
    def _neu(self, bett_neu: bool = False) -> None:
        """Nach jedem Anlass: Bettlampe und LEDs aus der Lage neu rechnen."""
        if not self.aktiv:
            return
        if self.abwesend:
            self._led_stellen()                      # nur das Bild "nicht da" - sonst ruht alles
            return
        self._bett(neu=bett_neu)
        self._led_stellen()
        chill = (self.chill, self.chill_pause, self.chill_knopf_da)
        if chill != self._chill_war:                 # der Knopf am PC liest es am Stand-Sensor
            self._chill_war = chill
            for h in list(self._hoerer):
                h()

    def _aufraeumen_nach_start(self) -> None:
        """Home Assistant war weg: Lagen, die nicht mehr stimmen, verwerfen."""
        if self.wecker == WECKER_KLINGELT and not self.klingelt:
            self.wecker = WECKER_AUS
        if self._box_gilt():
            if self.wecker == WECKER_LOESEN and not self.notaus:
                self.wecker = WECKER_AUS
            if self.sperre and not self.notaus and not self.haupt:
                self._sperre_setzen(False)
        self._spiegeln()

    def _sperre_setzen(self, an: bool) -> None:
        if self.sperre == an:
            return
        self.sperre = an
        if not an:
            self._sperre_aus_um = _jetzt()
            self._spaeter("bett_nachlauf_s", self.cfg["nachlauf_s"] + 1, self._neu)
        self._notiz("Not-Aus-Sperre " + ("gesetzt" if an else "vorbei"))
        self._spiegeln()
        self._merken()

    def _spiegeln(self) -> None:
        """Was Geraete noch als Helfer lesen (Rundanzeige, Box), dorthin schreiben."""
        for key, eid in (self.cfg.get("spiegel") or {}).items():
            wert = getattr(self, key, None)
            st = self.hass.states.get(eid)
            if st is None or wert is None:
                continue
            bereich = eid.split(".")[0]
            if bereich == "input_boolean":
                if (st.state == "on") != bool(wert):
                    self._ruf(bereich, "turn_on" if wert else "turn_off", {"entity_id": eid})
            elif st.state != str(wert):
                dienst, feld = ("select_option", "option") if bereich == "input_select" else ("set_value", "value")
                self._ruf(bereich, dienst, {"entity_id": eid, feld: str(wert)})

    def _ruf(self, bereich: str, dienst: str, daten: dict[str, Any]) -> None:
        """Einen Dienst anstossen, ohne zu warten. Fehler landen im Protokoll, nicht im Ablauf."""
        async def _tun() -> None:
            try:
                await self.hass.services.async_call(bereich, dienst, daten, blocking=True)
            except Exception as err:  # noqa: BLE001
                self._notiz(f"{bereich}.{dienst} gescheitert: {err}")

        self._los_damit(_tun())

    # --- die Box

    @callback
    def _box_gemeldet(self) -> None:
        if self.abwesend:
            self._abwesend_freigeben()
        if not self._box_gilt():
            if self._box_war_da:
                self._box_war_da = False
                self._taste_weg()
            return
        jetzt = _jetzt()
        abstand, self._gemeldet_um = jetzt - self._gemeldet_um, jetzt
        alt, lauf_alt = dict(self._lage), self._lauf_s
        self._lage_lesen()
        neustart = lauf_alt is not None and self._lauf_s is not None and self._lauf_s + 3 < lauf_alt
        if not self._box_war_da or neustart or not alt:
            # Die Box ist (wieder) da: ihre Stellung wird uebernommen, geschaltet wird nichts.
            self._box_war_da = True
            self._taste_weg()
            self._led_gesendet.clear()
            if self.sperre and not self.notaus and not self.haupt:
                self._sperre_setzen(False)
            if self.wecker == WECKER_LOESEN and not self.notaus:
                self.wecker = WECKER_AUS
                self._merken()
            self._spaeter("box_da", 2, self._neu)
            return
        if not self._tut_was():
            return
        if self.notaus != alt.get("nothalt", (False, 0))[0]:
            self._notaus_gewechselt(self.notaus)
        if self.haupt != alt.get("hauptschalter", (False, 0))[0]:
            self._haupt_gewechselt(self.haupt)
        if "start" in alt and "start" in self._lage and alt["start"] != self._lage["start"]:
            self._start(alt["start"], self._lage["start"], abstand)
        q = getattr(self.box, "quittung", None)
        if q is not None and not q.anzahl and self._led_gesendet.get("_quittung"):
            self._led_gesendet.clear()                     # die Quittierung hat die LEDs gestellt: neu senden
        self._farbe_pruefen()
        self._led_stellen()

    def _farbe_pruefen(self) -> None:
        """Zeigt die Box eine andere Farbe als bestellt, wird neu gesendet.

        Ein LED-Befehl, der bei schwachem WLAN ueber das Kabel des Displays ging, traegt keine Farbe: die LED
        schaltet, behaelt aber die alte (Max am 16.12.2026: Automatik an, die LED atmete tuerkis wie bei
        "Licht aus, PC laeuft"). Geprueft wird nur, wenn die Box selbst per WLAN gemeldet hat."""
        if getattr(self.box, "_box_weg", False):
            return
        for led in (LED_NOTHALT, LED_ALLE):
            stand = self._led_gesendet.get(led)
            if not stand or len(stand) < 4 or not stand[0] or not stand[3]:
                continue
            ist = next((x for x in (self.box.data or {}).get("leds", []) if isinstance(x, dict) and x.get("key") == LED_NOTHALT), None)
            if not ist or "farbe" not in ist:
                continue
            teile = stand[3][0].split(":")
            effekt = teile[1] if len(teile) > 1 else None
            if ist.get("farbe") == KABEL_FARBEN.get(teile[0]):
                continue                             # ueber das Kabel gestellt: dort heisst die Farbe wie ihr Wert
            if ist.get("farbe") != teile[0] or (effekt and ist.get("effekt") != effekt) or (
                    not effekt and ist.get("effekt") in ("atmen", "verlauf")) or ist.get("hell", stand[3][1]) != stand[3][1]:
                self._notiz(f"LED zeigt {ist.get('farbe')}/{ist.get('effekt')} statt {stand[3][0]}: neu senden")
                self._led_gesendet.pop(led, None)

    def _notaus_gewechselt(self, gedrueckt: bool) -> None:
        if gedrueckt:
            if self.wecker == WECKER_KLINGELT:
                # Es klingelt: der Not-Aus beendet nur das Klingeln und schaltet nichts aus
                self._notiz("Not-Aus beendet das Klingeln")
                self._ruf(DOMAIN, "weckruf_beenden", {})
                self._ruf(DOMAIN, "timer_stoppen", {})
                self.wecker = WECKER_LOESEN
                self._spiegeln()
                self._merken()
                self._neu()
                return
            # Der Not-Aus schaltet genauso aus wie der Hauptschalter (Max am 18.12.2026) - abends also mit dem
            # Nachtlicht am Bett und ohne Standby; dazu kommt nur die Sperre, bis er wieder heraus ist.
            self._automatik_aus()
            self._sperre_setzen(True)
            self._ausschalten("Not-Aus")
            return
        if self.wecker == WECKER_LOESEN:
            self.wecker = WECKER_AUS
            self._spiegeln()
            self._merken()
        elif self.sperre and not self.haupt:
            self._sperre_setzen(False)
        self._neu()

    def _haupt_gewechselt(self, ein: bool) -> None:
        if not ein:
            self._abend_ende("Hauptschalter aus")
            self._haupt_aus_um = _jetzt()
            self._spaeter("bett_nachlauf_h", self.cfg["nachlauf_s"] + 1, self._neu)
        if self.sperre:
            # Die Sperre endet erst, wenn der Not-Aus heraus UND der Hauptschalter auf Aus ist
            if not ein and not self.notaus:
                self._sperre_setzen(False)
            self._neu()
            return
        if self.notaus:
            return
        if ein:
            self._notiz("Hauptschalter ein: alles an")
            self._handy_ende()
            if not self.licht_an:
                self._overlay_setzen("einschalten", 300, 6)
            if self.nacht_szene:
                self.nacht_szene = False
            self._skript("skript_aus", False)
            self._skript("skript_an", True)
        else:
            self._automatik_aus()
            self._ausschalten("Hauptschalter aus")
        self._merken()
        self._neu()

    # ------------------------------------------------------------------ Abwesend

    def abwesend_setzen(self, an: bool, anlass: str = "") -> None:
        """Max ist nicht da (Schalter "Abwesend") - und zurueck (Schalter oder dreimal der Wandtaster)."""
        an = bool(an)
        if an == self.abwesend:
            return
        if an and not self.aktiv:
            raise ValueError("Die Zimmersteuerung ist aus")
        taster = self.cfg.get("abwesend_taster")
        if an:
            if self.musik:
                self.musik_setzen(False)
            st = self.hass.states.get(taster) if taster else None
            self.abwesend_war = {"automatik": self.automatik,
                                 "taster": st.state if st is not None and st.state not in ("unknown", "unavailable") else ""}
            self._abend_ende("abwesend")
            self._taste_weg()
            self._overlay_weg()
            for name in list(self._zeitgeber):
                self._spaeter_weg(name)
            self._bett_rampe_nr += 1                 # eine laufende Rampe an der Bettlampe hoert auf
            self.handy = False
            if self.wecker == WECKER_KLINGELT:
                self.wecker = WECKER_AUS
            self._automatik_aus()
            self.abwesend = True
            self.abwesend_licht_soll = None
            self._abwesend_drucke.clear()
            self._notiz("Abwesend an: nichts reagiert mehr, bis der Wandtaster dreimal gedrueckt wird" + (f" ({anlass})" if anlass else ""))
            self._abwesend_licht()
            self._abwesend_ruhe()
            self._abwesend_freigeben()
        else:
            self.abwesend = False
            war, self.abwesend_war = self.abwesend_war or {}, {}
            self.abwesend_licht_soll = None
            self._abwesend_drucke.clear()
            self._notiz("Abwesend aus: alles wieder wie gewohnt" + (f" ({anlass})" if anlass else ""))
            if taster:
                self._ruf("input_select", "select_option", {"entity_id": taster, "option": war.get("taster") or "normal"})
            if war.get("automatik") and not self.automatik and (eid := self.cfg.get("automatik")):
                self._ruf("switch", "turn_on", {"entity_id": eid})
            self._lage_lesen()                       # was an der Box inzwischen umgelegt wurde, gilt als Ausgangslage
            self._led_gesendet.clear()
        self._merken()
        self._neu(bett_neu=True)

    def _abwesend_freigeben(self) -> None:
        """Startet die Box neu (Stromausfall, Update), wartet sie pink darauf, dass jemand die Schalter passend
        stellt. Es ist aber niemand da: sie wird freigegeben, damit sie das Bild "nicht da" zeigt."""
        a = (self.box.data or {}).get("anlauf")
        if (not self.aktiv or not self.box.last_update_success or not isinstance(a, dict) or a.get("phase") != "schalter"
                or _jetzt() - self._abwesend_frei_um < 30):
            return
        self._abwesend_frei_um = _jetzt()
        self._notiz(f'Abwesend: Box wartet im Anlauf ("{a.get("hinweis") or ""}") - freigegeben')

        async def _tun() -> None:
            try:
                await self.box._post("/api/anlauf", {"frei": 1})  # noqa: SLF001
            except Exception as err:  # noqa: BLE001
                self._notiz(f"Box nicht freigegeben: {err}")
            self._led_gesendet.clear()
            self._spaeter("abwesend_led", 3, self._led_stellen)

        self._los_damit(_tun())

    def _abwesend_licht_zeit(self) -> bool | None:
        """Soll das Hauptlicht jetzt brennen? Von kurz vor Sonnenuntergang bis kurz nach Sonnenaufgang."""
        st = self.hass.states.get("sun.sun")
        if st is None or st.state not in ("above_horizon", "below_horizon"):
            return None
        if st.state == "below_horizon":
            return True
        jetzt = dt_util.utcnow()
        unter = dt_util.parse_datetime(str(st.attributes.get("next_setting") or ""))
        auf = dt_util.parse_datetime(str(st.attributes.get("next_rising") or ""))
        if unter is not None and (unter - jetzt).total_seconds() <= float(self.cfg["abwesend_vor_min"]) * 60:
            return True
        # der letzte Aufgang war ziemlich genau einen Tag vor dem naechsten
        if auf is not None and (jetzt - auf).total_seconds() + 86400 < float(self.cfg["abwesend_nach_min"]) * 60:
            return True
        return False

    def _abwesend_licht(self) -> None:
        """Max am 30.12.2026 (Korrektur): das Hauptlicht geht nicht von selbst an. Im Dunkeln (kurz vor
        Sonnenuntergang bis kurz nach Sonnenaufgang) ist der Wandtaster ein normaler Taster, am Tag ist er
        abgekoppelt; mit dem Ende der Zeit geht das Hauptlicht aus."""
        if not self.abwesend:
            return
        soll = bool(self._abwesend_licht_zeit()) if self.cfg["abwesend_licht"] else False
        if soll == self.abwesend_licht_soll:
            return
        self.abwesend_licht_soll = soll
        self._merken()
        self._notiz("Abwesend: Wandtaster " + ("schaltet das Licht (es ist dunkel)" if soll else "abgekoppelt (es ist hell)"))
        if taster := self.cfg.get("abwesend_taster"):
            self._ruf("input_select", "select_option",
                      {"entity_id": taster, "option": "normal" if soll else self.cfg["abwesend_taster_modus"]})
        if not soll and self.licht_an and (licht := self.cfg.get("licht")):
            self._ruf("light", "turn_off", {"entity_id": licht})

    def _abwesend_ruhe(self) -> None:
        """Bettlampe und die Dosen der Signalsaeule sind aus und bleiben aus (Max: "Selbstverstaendlichkeit")."""
        if self._ist("bettlampe") and (lampe := self.cfg.get("bettlampe")):
            self._ruf("light", "turn_off", {"entity_id": lampe})
        for key in ("wecker_an", "abend_aus"):
            for eid in (e for e in (self.cfg.get(key) or []) if isinstance(e, str)):
                st = self.hass.states.get(eid)
                if st is not None and st.state == "on":
                    self._ruf("homeassistant", "turn_off", {"entity_id": eid})

    def _abwesend_druck(self, anzahl: int) -> None:
        """Der Wandtaster ist abgekoppelt; dreimal kurz hintereinander beendet "Abwesend"."""
        jetzt = _jetzt()
        frist = float(self.cfg["abwesend_drucke_s"])
        self._abwesend_drucke = [t for t in self._abwesend_drucke if jetzt - t <= frist] + [jetzt] * anzahl
        if len(self._abwesend_drucke) >= int(self.cfg["abwesend_drucke"]):
            self.abwesend_setzen(False, "Wandtaster dreimal")

    # ------------------------------------------------------------------ Musikmodus

    def musik_setzen(self, an: bool) -> None:
        """Musikmodus (Knopf am Dashboard): Hauptlicht aus, Bettlampe frei, LEDs bunt - und zurueck."""
        an = bool(an)
        if an == self.musik:
            return
        if an and not self._tut_was():
            raise ValueError("Max ist als abwesend gemeldet" if self.abwesend else "Die Zimmersteuerung ist aus")
        licht = self.cfg.get("licht")
        if an:
            self.musik_licht_war = bool(self.licht_an or self.abend)
            self.musik = True
            self._notiz("Musikmodus an: Hauptlicht aus, die Bettlampe bleibt, wie Max sie stellt")
            self._abend_ende("Musikmodus")
            self._bett_rampe_nr += 1                 # eine laufende Rampe an der Bettlampe hoert auf
            if self.licht_an and licht:
                self._ruf("light", "turn_off", {"entity_id": licht})
        else:
            self.musik = False
            self._notiz("Musikmodus aus" + (": Licht wie vorher" if self.musik_licht_war else ""))
            if self.bett_stand.startswith("hand"):
                self.bett_stand = ""
            if self.musik_licht_war and self.haupt and not self.sperre and not self.licht_an:
                if self._abend_gilt():
                    self._abend_beginnen("Musikmodus vorbei")
                elif licht:
                    self._ruf("light", "turn_on", {"entity_id": licht, "transition": 1})
            self.musik_licht_war = False
        self._merken()
        self._neu(bett_neu=True)

    def _ausschalten(self, wer: str) -> None:
        """Alles aus - vom Hauptschalter wie vom Not-Aus. Abends bleibt die Bettlampe als Nachtlicht."""
        if self.musik:
            self.musik = self.musik_licht_war = False
            self._notiz(f"{wer}: Musikmodus beendet")
        if self.cfg["nacht_ablauf"] and self.spaet:
            self._notiz(f"{wer} am Abend: alles aus, Bettlampe als Nachtlicht, der PC faehrt spaeter herunter")
            self.nacht_szene = True
            aus = [e for e in (self.cfg.get("abend_aus") or [])
                   if isinstance(e, str) and (st := self.hass.states.get(e)) is not None and st.state == "on"]
            if aus:
                self._ruf("switch", "turn_off", {"entity_id": aus})
            self._alles_aus(standby=False, frist_s=int(self.cfg["nacht_pc_frist_s"]))
        else:
            self._notiz(f"{wer}: alles aus")
            self._alles_aus()

    def _alles_aus(self, **variablen: Any) -> None:
        self._overlay_weg()
        self._skript("skript_an", False)
        self._skript("skript_aus", True, **variablen)
        if self.nacht and self._handy_leer():
            self.handy = True
            self._spaeter("handy", self.cfg["handy_max_s"], self._handy_ende)
        self._merken()
        self._neu()

    def _automatik_aus(self) -> None:
        if (eid := self.cfg.get("automatik")) and self.automatik:
            self._ruf("switch", "turn_off", {"entity_id": eid})

    def _skript(self, key: str, an: bool, **variablen: Any) -> None:
        if self.demo:
            # Demo-Modus (Max am 16.12.2026): die Box reagiert wie immer, aber die Skripte "Arbeitsplatz an/aus"
            # laufen nicht - PC und Schreibtisch werden nicht angefasst. Nur das Licht, das sie sonst mitschalten.
            if an:
                self._notiz(f"Demo: {key} laeuft nicht, PC und Schreibtisch bleiben")
                if licht := self.cfg.get("licht"):
                    if key == "skript_aus":
                        self._ruf("light", "turn_off", {"entity_id": licht})
                    elif variablen.get("licht", True):
                        self._ruf("light", "turn_on", {"entity_id": licht})
            return
        if eid := self.cfg.get(key):
            daten: dict[str, Any] = {"entity_id": eid}
            if an and variablen:
                daten["variables"] = variablen
            self._ruf("script", "turn_on" if an else "turn_off", daten)

    def _handy_ende(self) -> None:
        if self.handy:
            self.handy = False
            self._spaeter_weg("handy")
            self._merken()
            self._led_stellen()

    # --- der Starttaster

    def _taste_weg(self) -> None:
        for name in ("_lang_timer", "_kurz_timer"):
            if ab := getattr(self, name):
                ab()
                setattr(self, name, None)
        self._taste = None
        if self._los is not None:
            self._los_um = _jetzt()
            self._los.set()

    def _start(self, alt: tuple[bool, int], neu: tuple[bool, int], abstand: float) -> None:
        (g0, z0), (g1, z1) = alt, neu
        n = z1 - z0
        if n < 0 or n > 3:
            n = 1 if (g1 and not g0) else 0
        # Liegen zwei Meldungen weit auseinander, waren es einzelne Druecke (nach dem Einschalten hoert
        # Home Assistant eine Weile nur alle 15 s hin; 11.12.2026: zwei Druecke kamen als ein Sprung an)
        if n > 1 and abstand > 2:
            n = 1
        if n == 0 and g1 and not g0:
            n = 1
        if self.meldung:
            self._taste_weg()
            return
        if self._tut_was() and self.garage_meldung:
            self._taste_weg()
            if n >= 1:
                self._garage_schliessen()
            return
        jetzt = _jetzt()
        if n >= 1:
            if jetzt < self._schlucken_bis:
                self._taste_weg()
            elif n >= 2 or self._taste is not None or self._kurz_timer is not None:
                # zwei Druecke in einer Meldung, ein neuer Druck waehrend der alte fuer uns noch laeuft,
                # oder ein zweiter in der Wartezeit nach einem kurzen: Doppeldruck
                self._taste_weg()
                self._schlucken_bis = jetzt + 1.0
                self._doppelt()
            else:
                self._taste = {"seit": jetzt, "lang": False}
                if g1:
                    self._lang_timer = async_call_later(self.hass, self.cfg["lang_s"], self._lang_faellig)
        if not g1 and self._taste is not None:
            # losgelassen (oder der ganze Druck lag zwischen zwei Meldungen)
            taste, self._taste = self._taste, None
            if self._lang_timer:
                self._lang_timer()
                self._lang_timer = None
            if taste["lang"]:
                self._los_um = jetzt
                if self._los is not None:
                    self._los.set()
            else:
                self._kurz_timer = async_call_later(self.hass, self.cfg["doppel_s"], self._kurz_faellig)

    @callback
    def _lang_faellig(self, _jetzt) -> None:
        self._lang_timer = None
        if self._taste is None or not self._tut_was() or self.meldung or self.garage_meldung:
            return
        self._taste["lang"] = True
        self._los = asyncio.Event()
        self._los_damit(self._lang(), lang=True)

    @callback
    def _kurz_faellig(self, _jetzt) -> None:
        self._kurz_timer = None
        if self._tut_was() and not self.meldung and not self.garage_meldung:
            self._kurz()

    def _doppelt(self) -> None:
        """Doppeldruck: die Helligkeits-Automatik umschalten."""
        if self.cfg["doppeldruck"] != "automatik":
            self._notiz("Start doppelt: nichts eingestellt")
            return
        self._notiz("Start doppelt: Helligkeits-Automatik umschalten")
        self._doppel_um = _jetzt()
        if eid := self.cfg.get("automatik"):
            self._ruf("switch", "toggle", {"entity_id": eid})

    def _kurz(self) -> None:
        licht = self.cfg.get("licht")
        if self.nach_wecker and not self.licht_an:
            self._notiz("Start kurz: Bettlampe nach dem Wecker aus")
            self.nach_wecker = False
        elif (not self.haupt or self.sperre) and self.licht_an and self.spaet and self.cfg["nacht_ablauf"]:
            # nach "Start lang" in der Nacht: Hauptlicht und Bettlampe gehen zusammen aus
            self._notiz("Start kurz: Licht und Bettlampe aus")
            self.nacht_szene = self.nach_wecker = False
            if licht:
                self._ruf("light", "turn_off", {"entity_id": licht, "transition": 2})
        elif (not self.haupt or self.sperre) and not self.licht_an and self.spaet:
            self.nacht_szene = not self.nacht_szene
            self._notiz("Start kurz: Bettlampe " + ("ein" if self.nacht_szene else "aus"))
        elif self.abend and not self.licht_an:
            self._notiz("Start kurz: Abendlicht aus")
            self._abend_ende("Start-Taster")
        elif not self.licht_an and self._abend_gilt():
            self._notiz("Start kurz: Abendlicht an")
            self._abend_beginnen("Start-Taster")              # ohne das Hauptlicht erst einzuschalten
        elif self.licht_an:
            # Nach dem Wecker geht die Bettlampe mit aus (Max am 18.12.2026: "weil ich noch im Bett liegen wollte")
            self._notiz("Start kurz: Licht aus" + (" und Bettlampe nach dem Wecker aus" if self.nach_wecker else ""))
            self.nach_wecker = False
            self.bett_taster = True
            if licht:
                self._ruf("light", "turn_off", {"entity_id": licht, "transition": 2})
        else:
            self._notiz("Start kurz: Licht an")
            if licht:
                self._ruf("light", "turn_on", {"entity_id": licht, "transition": 1})
            self._overlay_setzen("einschalten", 300, 6)
        self._merken()
        self._neu()

    async def _lang(self) -> None:
        if self.sperre and not self.notaus:
            # Nach einem Not-Aus: Start lang holt den Platz zurueck, das laufende "alles aus" wird abgebrochen
            self._notiz("Start lang: Arbeitsplatz zurueckholen")
            self._handy_ende()
            self._sperre_setzen(False)
            self._skript("skript_aus", False)
            self._skript("skript_an", True, licht=False)
            self._neu()
            return
        if (not self.haupt or self.sperre) and not self.licht_an and self.spaet:
            # Abends, alles aus: lang schaltet das Hauptlicht ein, ohne zu dimmen (Max am 11.12.2026)
            self._notiz("Start lang: Licht an")
            if licht := self.cfg.get("licht"):
                self._ruf("light", "turn_on", {"entity_id": licht, "transition": 1})
            self._overlay_setzen("einschalten", 300, 6)
            self._led_stellen()
            return
        try:
            await self._dimmen()
        finally:
            self._dimmt = False
            self._los = None
            self._neu()

    # --- Dimmen

    async def _dimmer(self, **params: Any) -> None:
        """Ein Light.Set an den Dimmer (Shelly). Light.DimUp/DimDown/DimStop nie: beim Stopp sprang er
        jedes Mal anders weit weiter (gemessen 2 bis 9 %, 15.12.2026)."""
        if geraet := self.cfg.get("dimmer_geraet"):
            await self.hass.services.async_call(
                "shelly", "command", {"device_id": geraet, "command": "Light.Set", "params": {"id": 0, **params}},
                blocking=True,
            )
        elif licht := self.cfg.get("licht"):
            await self.hass.services.async_call(
                "light", "turn_on",
                {"entity_id": licht, "brightness_pct": params["brightness"], "transition": params["transition_duration"]},
                blocking=True,
            )

    def _bett_folgt(self) -> bool:
        """Die Bettlampe brennt in der Szene, die dem Hauptlicht folgt - und keine Automatik regelt."""
        return (self._ist("bettlampe") and not self.automatik and not self.musik
                and self.bett_stand.split(":")[0] == "lava")

    def _dimm_live_weg(self) -> None:
        self._dimm_live = None
        self._led_stellen()

    async def _dimmen(self) -> None:
        """Solange gehalten wird, faehrt das Licht gleichmaessig - beim Loslassen bleibt es genau dort.

        Home Assistant faehrt die Rampe selbst: ein Light.Set bis ganz oben bzw. ganz unten mit passender
        Uebergangszeit, beim Loslassen ein zweites auf den Wert, bei dem das Licht gerade ist. Nennt das
        Display kurz darauf die Zahl, die beim Loslassen dastand, gilt die (hoechstens fuenf Prozent daneben).
        """
        rate, halt = float(self.cfg["dimm_rate"]), float(self.cfg["dimm_halt_s"])
        an = self.licht_an
        von = self.licht_pct if an else 0
        hoch = True if (not an or von <= 10) else (False if von >= 95 else bool(self.hoch))
        ziel = 100 if hoch else 1
        dauer = max(abs(ziel - von) / rate, halt)
        los = self._los or asyncio.Event()

        def wert_um(t: float) -> int:
            return max(1, min(100, round(von + (rate if hoch else -rate) * (t - ab))))

        self._dimmt = True
        self._bett_rampe_nr += 1                     # am Taster wird gedimmt: eine laufende Rampe hoert auf
        bett = self._bett_folgt()
        ab = _jetzt()
        self._notiz(f"dimmen {'heller' if hoch else 'dunkler'} von {von} %")
        try:
            await self._dimmer(on=True, brightness=ziel, transition_duration=round(dauer, 2))
        except Exception as err:  # noqa: BLE001
            self._notiz(f"dimmen gescheitert: {err}")
            return
        lampe, zuletzt, led_um = self.cfg.get("bettlampe"), None, ab
        while not los.is_set():
            rest = dauer - (_jetzt() - ab)
            if rest <= 0:
                break
            try:
                await asyncio.wait_for(los.wait(), min(rest, float(self.cfg["bett_takt_s"]) if bett else 0.5))
            except asyncio.TimeoutError:
                pass
            if not los.is_set() and _jetzt() - led_um >= 0.5:
                led_um = _jetzt()
                self._dimm_live = wert_um(led_um)    # die RGB-LED im Not-Aus dimmt sichtbar mit
                self._led_stellen()
            if bett and not los.is_set() and (w := wert_um(_jetzt())) != zuletzt:
                zuletzt = w
                self._ruf("light", "turn_on", {"entity_id": lampe, "brightness_pct": w})
        if los.is_set():
            wert = wert_um(self._los_um)
            self._dimmwert = self.hass.loop.create_future()
            try:
                await self._dimmer(brightness=wert, transition_duration=halt)
                try:
                    anzeige = await asyncio.wait_for(self._dimmwert, 0.4)
                except asyncio.TimeoutError:
                    anzeige = None
                if anzeige is not None and 1 <= anzeige <= 100 and anzeige != wert and abs(anzeige - wert) <= 5:
                    wert = anzeige
                    await self._dimmer(brightness=wert, transition_duration=halt)
            except Exception as err:  # noqa: BLE001
                self._notiz(f"dimmen anhalten gescheitert: {err}")
            finally:
                self._dimmwert = None
        else:
            # Ende der Rampe und der Taster wird noch gehalten: die gruene LED blinkt schnell,
            # bis losgelassen wird, mindestens aber eine Sekunde
            wert = ziel
            self._overlay_setzen("anschlag", 150, 16)
            self._led_stellen()
            um = _jetzt()
            try:
                await asyncio.wait_for(los.wait(), 15)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(max(0.0, 1 - (_jetzt() - um)))
            self._overlay_weg()
        self._dimm_live = wert                       # gilt, bis das Licht selbst seinen neuen Wert meldet
        self._led_stellen()
        self._spaeter("dimm_live", 4, self._dimm_live_weg)
        self._notiz(f"dimmen fertig bei {wert} %")
        if bett and lampe:
            # Die Bettlampe bekommt den Endwert gleich mit; ihr Stand steht damit schon richtig
            self.bett_stand = f"{self.bett_stand.split(':')[0]}:{wert}"
            # Home Assistant kennt den neuen Wert des Hauptlichts erst einen Augenblick spaeter (der Dimmer
            # meldet unterwegs nichts): so lange nicht nach dem alten Wert nachstellen, sonst huepft sie
            self._bett_ruhe_bis = _jetzt() + 3
            self._spaeter("bett_ruhe", 3.1, self._neu)
            self._ruf("light", "turn_on", {"entity_id": lampe, "brightness_pct": wert})
        self.hoch = not hoch
        self._spiegeln()
        self._merken()

    @callback
    def _dimmwert_gemeldet(self, event: Event) -> None:
        """Das Display nennt die Zahl, die beim Loslassen dastand (Text "<Zeit>:<Wert>")."""
        neu = event.data.get("new_state")
        if neu is None or self._dimmwert is None or self._dimmwert.done():
            return
        try:
            self._dimmwert.set_result(int(str(neu.state).split(":")[-1]))
        except ValueError:
            pass

    # --- Licht, Automatik, Wecker

    # --- der Wandtaster (Max am 16.12.2026): "Wenn Licht an und ich den Taster an der Wand betaetige, geht
    # Schreibtisch, Bettlampe, Signalsaeule, Hauptlicht aus, bei erneutem Betaetigen wieder zurueck."
    # Das Hauptlicht schaltet der Dimmer selbst. Geht es kurz nach einem einfachen Druck aus, gehen die Dosen aus
    # "wand_geraete" und die Bettlampe mit; welche an waren, wird gemerkt. Geht das Licht wieder an, kommen sie zurueck.

    @callback
    def _wand_gemeldet(self, event: Event) -> None:
        neu = event.data.get("new_state")
        if self.abwesend:
            # Nur echte neue Druecke zaehlen - nicht, dass der Dimmer nach einer Luecke wieder da ist
            alt = event.data.get("old_state")
            if (neu is None or alt is None or neu.state in ("unknown", "unavailable")
                    or alt.state in ("unknown", "unavailable") or neu.state == alt.state):
                return
            anzahl = {"single_push": 1, "double_push": 2, "triple_push": 3}.get(neu.attributes.get("event_type"), 0)
            if anzahl:
                self._abwesend_druck(anzahl)
            return
        if neu is None or neu.state in ("unknown", "unavailable") or neu.attributes.get("event_type") != "single_push":
            return
        self._wand_um = _jetzt()
        um = self._licht_aus_um
        if um is not None and _jetzt() - um < WAND_FRIST_S and not self.licht_an and not self.abend:
            self._wand_aus()                         # das Licht war schneller gemeldet als der Druck

    def _wand_aus(self) -> None:
        if not self._tut_was() or self.wand_weg is not None:
            return
        dosen = [e for e in (self.cfg.get("wand_geraete") or []) if isinstance(e, str)]
        an = [e for e in dosen if (st := self.hass.states.get(e)) is not None and st.state == "on"]
        self.wand_weg = [] if self.demo else an
        self._wand_um = 0.0
        self._spaeter_weg("wand_pause")              # eine laufende Wandtaster-Pause ist damit erledigt
        self._merken()
        self._notiz("Wandtaster: alles aus" + (" (Demo: Dosen bleiben)" if self.demo else ""))
        if self.wand_weg:
            self._ruf("switch", "turn_off", {"entity_id": self.wand_weg})
        self._neu()

    def _wand_zurueck(self) -> None:
        dosen, self.wand_weg = self.wand_weg or [], None
        abend = self._abend_gilt()
        if abend:
            dosen = [e for e in dosen if e not in (self.cfg.get("abend_aus") or [])]   # die bleiben am Abend aus
        self._merken()
        self._notiz("Wandtaster: wieder zurueck")
        if dosen and not self.demo:
            self._ruf("switch", "turn_on", {"entity_id": dosen})
        if abend and self.cfg["wand_pause_s"] > 0:
            self._wand_pause()
        else:
            self._abend_beginnen("nach dem Wandtaster")

    def _wand_pause(self) -> None:
        """Am Abend per Wandtaster eingeschaltet: erst einmal normales Licht, der Abendmodus wartet."""
        dauer = self.cfg["wand_pause_s"]
        self._notiz(f"Wandtaster am Abend: {dauer} s normales Licht, dann Abendmodus")
        self._spaeter("wand_pause", dauer, self._wand_pause_ende)

    def _wand_pause_ende(self) -> None:
        if self.licht_an and not self.abend:
            self._abend_beginnen("nach dem Wandtaster")
            self._neu()

    # --- der Abend

    def _abend_gilt(self) -> bool:
        """Jetzt waere Abendmodus: Uhrzeit, alles eingeschaltet, Automatik an.

        Ob gerade am PC gearbeitet wird, zaehlt nicht (Max am 16.12.2026: "Abendmodus wird dann gestartet, egal ob
        man am PC ist oder nicht") - am Abend ersetzt er das Hauptlicht, wann immer es mit Automatik anginge."""
        return (self._tut_was() and not self.musik and self.abend_zeit and self.haupt and not self.sperre and self.automatik
                and not self.chill_pause and not self._ist("arbeitslicht") and "abend_vor" not in self._zeitgeber
                and not self._ist("klingelt") and self.wand_weg is None and "wand_pause" not in self._zeitgeber)

    def _abend_beginnen(self, anlass: str) -> None:
        if not self._abend_gilt():
            return
        self.abend = True
        self._merken()
        self._notiz(f"Abend ({anlass}): Hauptlicht aus, Bettlampe in der Abendszene")
        if self.licht_an and (licht := self.cfg.get("licht")):
            self._ruf("light", "turn_off", {"entity_id": licht})
        aus = [e for e in (self.cfg.get("abend_aus") or [])
               if isinstance(e, str) and (st := self.hass.states.get(e)) is not None and st.state == "on"]
        if aus:
            self._ruf("switch", "turn_off", {"entity_id": aus})
        self._neu()

    def _abend_nach_vorstufe(self) -> None:
        if not self.abend and self.licht_an and not self._ist("arbeitslicht"):
            self._abend_beginnen("kein Arbeitslicht mehr")
            self._neu()

    def _abend_ende(self, anlass: str) -> None:
        if not self.abend:
            return
        self.abend = False
        self._merken()
        self._notiz(f"Abend vorbei ({anlass})")

    @callback
    def _vor_wecker(self) -> None:
        """Kurz vor der Weckzeit: die Dosen aus "wecker_an" einschalten (einmal je Weckzeit)."""
        st = self.hass.states.get(self.cfg.get("wecker_zeit") or "")
        dosen = [e for e in (self.cfg.get("wecker_an") or []) if isinstance(e, str)]
        zeit = dt_util.parse_datetime(st.state) if st is not None else None
        if zeit is None or not dosen or not self._tut_was() or st.state == self._vor_wecker_fuer:
            return
        rest = (zeit - dt_util.utcnow()).total_seconds()
        if not 0 <= rest <= self.cfg["wecker_vor_s"] + 60:
            return
        self._vor_wecker_fuer = st.state

        def _an() -> None:
            an = [e for e in dosen if (d := self.hass.states.get(e)) is not None and d.state == "off"]
            self._notiz("Gleich klingelt der Wecker: " + (", ".join(an) + " an" if an else "die Dosen sind schon an"))
            if an and self._tut_was():
                self._ruf("switch", "turn_on", {"entity_id": an})

        if rest > self.cfg["wecker_vor_s"]:          # die Minute trifft es nicht genau: auf die Sekunde warten
            self._spaeter("vor_wecker", rest - self.cfg["wecker_vor_s"], _an)
        else:
            _an()

    def _abfahrt_segmente(self) -> tuple[int, int]:
        """(wie viele Segmente der Bettlampe jetzt rot sind, wie viele sie hat)."""
        lampe = self._st("bettlampe")
        anzahl = int((lampe.attributes.get("segmente") if lampe is not None else 0) or 0)
        st = self.hass.states.get(self.cfg.get("abfahrt_zeit") or "")
        zeit = dt_util.parse_datetime(st.state) if st is not None else None
        if not anzahl or zeit is None:
            return 0, anzahl
        rest = (zeit - dt_util.utcnow()).total_seconds()
        if rest <= 0:
            return anzahl, anzahl                    # die Zeit ist erreicht: auch das letzte
        vor = float(self.cfg["abfahrt_vor_s"])
        return max(0, min(anzahl - 1, int(anzahl * (vor - rest) / vor))), anzahl

    @callback
    def _abend_minute(self, _zeit=None) -> None:
        if self.abwesend:
            self._abwesend_licht()
            self._abwesend_ruhe()
            return
        self._vor_wecker()
        if self.bett_stand.startswith("abfahrt:"):   # das naechste Segment ist dran
            self._bett()
        zeit = self.abend_zeit
        # Nur wenn das Licht an ist: sonst ginge die Bettlampe von selbst an. Jede Minute, nicht nur um 21 Uhr -
        # so greift es auch nach einem Neustart von Home Assistant.
        if self.abend and self._ist("arbeitslicht"):
            # nach einem Neustart von Home Assistant: der Wechsel zum Arbeitslicht wurde verpasst
            self._abend_ende("Arbeitslicht")
            if not self.licht_an and (licht := self.cfg.get("licht")):
                self._ruf("light", "turn_on", {"entity_id": licht, "transition": 1})
            self._neu()
        elif zeit and self.licht_an and not self.abend and not self._dimmt:
            self._abend_beginnen("es ist so weit")
        elif not zeit and self._abend_zeit_war and self.abend:
            self._abend_ende("Uhrzeit")
            self._neu()
        if zeit != self._abend_zeit_war:             # der Knopf am PC kommt und geht mit der Abendzeit
            self._abend_zeit_war = zeit
            self._neu()
        self._abend_zeit_war = zeit

    def _abend_licht_an(self) -> None:
        """Im Abendmodus ging das Hauptlicht an: am Wandtaster heisst das "alles aus", sonst bleibt es beim Abend."""
        if not self.abend:
            return
        if _jetzt() - self._wand_um < WAND_FRIST_S:
            self._abend_ende("Wandtaster")
            if self.licht_an and (licht := self.cfg.get("licht")):
                self._ruf("light", "turn_off", {"entity_id": licht})
            self._wand_aus()
        elif self._abend_gilt():
            self._abend_beginnen("Licht eingeschaltet")       # mit Automatik gibt es am Abend kein Hauptlicht
        else:
            self._abend_ende("Licht eingeschaltet")
        self._neu()

    def _abend_einschalten(self) -> None:
        """Das Licht ging am Abend mit Automatik an, ohne dass der Abendmodus lief: er ersetzt es."""
        if self.licht_an and not self.abend and self.wand_weg is None:
            if _jetzt() - self._wand_um < WAND_FRIST_S and self.cfg["wand_pause_s"] > 0 and self._abend_gilt():
                self._wand_pause()                   # am Wandtaster eingeschaltet: erst normales Licht
                return
            self._abend_beginnen("Licht eingeschaltet")

    @callback
    def _licht_gemeldet(self, event: Event) -> None:
        alt, neu = event.data.get("old_state"), event.data.get("new_state")
        if self.abwesend:
            return
        war_an, ist_an = alt is not None and alt.state == "on", neu is not None and neu.state == "on"
        if ist_an and not war_an and self.wand_weg is not None:
            self._wand_zurueck()
        elif ist_an and not war_an and self.abend:
            self._spaeter("abendlicht", 1.0, self._abend_licht_an)     # der Druck am Wandtaster kann spaeter gemeldet werden
        elif ist_an and not war_an and self._abend_gilt():
            self._spaeter("abendlicht", 1.0, self._abend_einschalten)
        elif (war_an and not ist_an and neu is not None and neu.state == "off" and not self.abend
              and _jetzt() - self._wand_um < WAND_FRIST_S):
            self._licht_aus_um = _jetzt()
            self._wand_aus()
        if ist_an and not war_an:
            self._licht_aus_um = None
            if self._overlay and self._overlay[0] in ("einschalten", "nachleuchten"):
                self._overlay_weg()
            if self.bett_taster:
                self.bett_taster = False             # Hauptlicht wieder an: "am Bett ausgeschaltet" ist erledigt
                self._merken()
        elif war_an and not ist_an:
            self._licht_aus_um = _jetzt()
            self._ausgleich_setzen(0)                # ein Ausgleich verfaellt mit dem Licht
            h = self._haupt_aus_um
            alles_aus = self.aus_laeuft or self.sperre or (not self.haupt and h is not None and _jetzt() - h < 30)
            if self._tut_was() and not alles_aus:
                self._overlay_setzen("nachleuchten", 0, 1.5)      # die Start-LED leuchtet kurz nach
            self._spaeter("erinnern", 2.1, self._led_stellen)
        if not self._tut_was():
            return
        self._neu()

    @callback
    def _automatik_gemeldet(self, event: Event) -> None:
        alt, neu = event.data.get("old_state"), event.data.get("new_state")
        if alt is None or neu is None or alt.state not in ("on", "off") or neu.state not in ("on", "off"):
            return
        if self.abwesend and neu.state == "on":
            self._automatik_aus()                    # nicht da: die Automatik bleibt aus, wer sie auch einschaltet
        if not self._tut_was():
            return
        if neu.state == "on":
            self._ausgleich_setzen(0)                # die Automatik regelt selbst
            if self.cfg["led_bestaetigung"]:
                self._overlay_setzen("automatik_an", 80, 1.5)     # schnelles Flackern
        elif self.cfg["led_bestaetigung"] and (self.licht_an or _jetzt() - self._doppel_um < 3):
            self._overlay_setzen("automatik_aus", 400, 1.6)       # zweimal langsam
        if neu.state == "off":
            self._abend_ende("Automatik aus")
        elif self.licht_an:
            self._abend_beginnen("Automatik eingeschaltet")
        self._neu()

    @callback
    def _klingeln_gemeldet(self, event: Event) -> None:
        alt, neu = event.data.get("old_state"), event.data.get("new_state")
        if alt is None or neu is None or self.abwesend:
            return
        wecker = event.data.get("entity_id") == self.cfg.get("klingelt")
        if neu.state == "on" and alt.state != "on":
            if not self.notaus and not self.sperre:
                self.wecker = WECKER_KLINGELT
            self.handy = False
            self._spaeter_weg("handy")
        elif alt.state == "on" and neu.state != "on":
            if wecker:
                self.nach_wecker = True              # die Bettlampe bleibt nach dem Wecker an
            if not self.klingelt and self.wecker == WECKER_KLINGELT:
                self.wecker = WECKER_AUS
        else:
            return
        self._spiegeln()
        self._merken()
        self._neu()                                  # der Wecker geht auch im Demo-Modus durch

    @callback
    def _auto_gemeldet(self, event: Event) -> None:
        alt, neu = event.data.get("old_state"), event.data.get("new_state")
        if alt is not None and neu is not None and alt.state == "on" and neu.state == "off" and self.nach_wecker:
            self.nach_wecker = False                 # das Auto hat die Garage verlassen
            self._merken()
            self._neu()

    @callback
    def _demo_gemeldet(self, event: Event) -> None:
        self._led_gesendet.clear()
        self._neu(bett_neu=True)

    @callback
    def _lage_gemeldet(self, event: Event) -> None:
        if self.abwesend:
            if event.data.get("entity_id") == "sun.sun":
                self._abwesend_licht()
            return
        if self.handy and not self._handy_leer():
            self._handy_ende()
        self._garage_pruefen()
        self._chill_arbeit()
        # Max am 17.12.2026: am PC oder bei offener Druckertuer (Arbeitslicht) gibt es auch abends das normale
        # Licht; faellt das Arbeitslicht weg, kommt das Abendlicht zurueck.
        arbeit = self._ist("arbeitslicht")
        if arbeit != self._arbeit_war:
            self._arbeit_war = arbeit
            if arbeit and self.abend:
                self._abend_ende("Arbeitslicht")
                if not self.licht_an and (licht := self.cfg.get("licht")):
                    self._ruf("light", "turn_on", {"entity_id": licht, "transition": 1})
            elif not arbeit and not self.abend and self.licht_an and not self._dimmt and not self.chill_pause:
                # Erst die Vorstufe der Lichtautomatik (halbe Helligkeit, Max am 17.12.2026), dann der Abend
                try:
                    warte = float(self._st("vorstufe_zahl").state) * 60 if self.abend_zeit else 0.0
                except (AttributeError, ValueError):
                    warte = 0.0
                if warte > 0:
                    self._spaeter("abend_vor", warte, self._abend_nach_vorstufe)
                else:
                    self._abend_beginnen("kein Arbeitslicht mehr")
            if arbeit:
                self._spaeter_weg("abend_vor")
        self._neu()

    # ------------------------------------------------------------------ LEDs

    def _overlay_setzen(self, name: str, takt: int, dauer: float) -> None:
        self._overlay = (name, takt)
        if self._overlay_timer:
            self._overlay_timer()

        @callback
        def _vorbei(_jetzt) -> None:
            self._overlay_timer = None
            self._overlay = None
            self._led_stellen()

        self._overlay_timer = async_call_later(self.hass, dauer, _vorbei)

    def _overlay_weg(self) -> None:
        self._overlay = None
        if self._overlay_timer:
            self._overlay_timer()
            self._overlay_timer = None

    def _rgb_bild(self, name: str, periode: int) -> tuple:
        """Farbe und Bild eines Zustands, wie eingestellt: (an, Takt, Wechsel, Farbe[:effekt:periode[:Farbe 2]])."""
        farbe, art = self.cfg["farbe_" + name], self.cfg["bild_" + name]
        if art == "blinkt":
            return (True, LED_BLINKT_MS, False, farbe)
        if art == "atmet":
            return (True, 0, False, f"{farbe}:atmen:{periode}")
        if art == "verlauf":
            return (True, 0, False, f'{farbe}:verlauf:12000:{self.cfg["farbe_automatik2"]}')
        return (True, 0, False, farbe)

    def _led_soll(self) -> dict[str, tuple]:
        """Das Bild der LEDs aus der Lage: LED -> (an, Takt in ms, im Wechsel[, Farbe der RGB-LED im Not-Aus]).

        Die Farbe ist "name" (fest) oder "name:effekt:periode_ms[:zweite Farbe]" (atmen, verlauf).

        Farben (Max am 16.12.2026): Rot = wichtig, Gelb = mittel, beim Wecker kraeftig bunt; Pink zeigt die
        Box selbst, solange sie hochfaehrt oder ein Schalter falsch steht."""
        # Der Starttaster hat seit Box 1.18.0 auch eine RGB-LED (Max am 17.12.2026). Sie sagt, was das Licht macht
        # und was ein Druck tut: aus = Licht aus, gruen = Licht an (so hell wie das Licht), gruen atmet = Automatik
        # regelt, blau = Abendmodus, rot = der Taster ist gesperrt, rot blinkt = Wecker, blaues Flackern = Automatik
        # umgeschaltet. Durch die gruene Kappe kommen Gruen, Tuerkis, Pink, Blau und Rot gut; Gelb und Orange nicht.
        # Bei "alle" steht ihre Farbe an sechster Stelle.
        c = self.cfg
        if self.abwesend:
            bild = f'{c["abwesend_farbe"]}:saege:{int(c["abwesend_periode_ms"])}:{c["abwesend_farbe2"]}'
            return {LED_ALLE: (True, 0, False, bild, 100, bild)}                    # nicht da: beide im Gleichschritt
        if self.klingelt and self.wecker != WECKER_LOESEN:
            return {LED_ALLE: (True, 500, False, c["farbe_wecker"], 100, "rot")}     # es klingelt: beide blinken
        if self.handy:
            return {LED_ALLE: (True, 400, True, c["farbe_handy"], 100, "gruen")}     # Handy nicht am Ladegeraet: im Wechsel
        if self.musik and not self.sperre and self.wecker != WECKER_LOESEN and not self._overlay:
            return {LED_ALLE: (True, int(c["musik_takt_ms"]), True, "bunt", 100, "bunt")}   # Musikmodus: bunt im Wechsel
        # Im Abendmodus ist das Hauptlicht aus, aber "Licht" ist an (Max am 16.12.2026: "der gruene Taster muss
        # weiterhin an sein, weil Licht ist ja eigentlich an") - die LEDs zeigen dasselbe wie mit Licht.
        licht_an = self.licht_an or self.abend
        auto = licht_an and self.automatik                        # die Helligkeits-Automatik regelt gerade
        bild = {"an": (True, 0, False), "aus": (False, 0, False), "blinkt": (True, LED_BLINKT_MS, False)}
        if self._overlay:
            start = (True, self._overlay[1], False, "blau" if self._overlay[0].startswith("automatik") else "gruen")
        elif self.sperre or self.wecker == WECKER_LOESEN:
            start = (True, 0, False, "rot")                       # gesperrt: der Taster schaltet nichts ein
        elif self.nacht_szene and not licht_an and c["nacht_ablauf"]:
            start = (True, 0, False, c["farbe_nachtlicht"], -int(c["nachtlicht_led"]))   # Nachtlicht am Bett ist an
        elif self.abend:
            start = (True, 0, False, "blau")                      # Abendmodus: Hauptlicht aus, Abendlicht an
        elif auto:
            start = (*bild[c["led_gruen_automatik"]], "gruen:atmen:4000" if c["led_gruen_automatik"] == "an" else "gruen")
        elif licht_an and c["led_gruen_licht"]:
            pct = self._dimm_live if self._dimm_live is not None else self.licht_pct
            start = (True, 0, False, "gruen", 5 * round((20 + 0.8 * max(1, min(100, pct))) / 5))
        else:
            start = (False, 0, False, "gruen")
        if self.wecker == WECKER_LOESEN:
            nothalt = (True, 150, False, c["farbe_wichtig"])      # Not-Aus hat den Wecker beendet und steckt noch
        elif self.sperre and self.notaus:
            nothalt = (True, 500, False, c["farbe_wichtig"])      # Not-Aus steckt: rot blinkt
        elif self.sperre:
            nothalt = self._rgb_bild("wichtig", 2000)             # heraus, aber noch gesperrt: rot atmet
        elif self.garage_offen:
            nothalt = self._rgb_bild("hinweis", 4000)             # Garagentor offen: gelb atmet
        elif auto:
            name = "arbeit" if self._ist("arbeitslicht") else "automatik"
            if c["led_blau_automatik"] == "an":
                nothalt = self._rgb_bild(name, 4000)
            else:
                nothalt = (*bild[c["led_blau_automatik"]], c["farbe_" + name])
        elif self.licht_an and c["led_licht"]:
            # ohne Automatik: so hell wie das Licht, damit man beim Dimmen sieht, dass sich etwas tut
            pct = self._dimm_live if self._dimm_live is not None else self.licht_pct
            nothalt = (True, 0, False, c["farbe_licht"], 5 * round((20 + 0.8 * max(1, min(100, pct))) / 5))
        else:
            nothalt = (self.erinnerung, *self._rgb_bild("erinnerung", 5000)[1:])
        return {LED_START: start, LED_NOTHALT: nothalt}

    @callback
    def _led_stellen(self) -> None:
        if not self.aktiv:
            return
        if self._led_laeuft:
            self._led_nochmal = True
            return
        self._los_damit(self._led_senden())

    async def _led_senden(self) -> None:
        self._led_laeuft = True
        try:
            while True:
                self._led_nochmal = False
                q = getattr(self.box, "quittung", None)
                if q is not None and q.anzahl:
                    self._led_gesendet = {"_quittung": (True,)}   # die Quittierung zeigt ihr eigenes Bild
                    return
                if not self.box.last_update_success:
                    self._led_gesendet.clear()
                    return
                soll = self._led_soll()
                if LED_ALLE in self._led_gesendet and LED_ALLE not in soll:
                    self._led_gesendet.clear()                    # aus dem Gleichschritt zurueck: beide neu
                nacht = 1 if self.nacht else 0
                for led, bild in soll.items():
                    an, takt, wechsel = bild[:3]
                    farbe = bild[3] if len(bild) > 3 else None
                    hell = int(self.cfg["led_hell_nacht" if nacht else "led_hell_tag"])
                    if len(bild) > 4 and bild[4] < 0:
                        hell = -bild[4]                               # fester Wert, nicht nach Tag und Nacht
                    elif len(bild) > 4:
                        hell = max(2, round(hell * bild[4] / 100))
                    start_farbe = bild[5] if len(bild) > 5 else None      # bei "alle": die Farbe des Starttasters
                    stand = (an, takt, wechsel, (farbe, hell, start_farbe) if an else None, nacht)
                    if self._led_gesendet.get(led) == stand:
                        continue
                    params: dict[str, Any] = {"an": 1 if an else 0, "nacht": nacht}
                    if an and farbe:
                        teile = farbe.split(":")
                        params["farbe"] = teile[0]
                        params["effekt"] = teile[1] if len(teile) > 1 else "fest"
                        if len(teile) > 2:
                            params["periode"] = teile[2]
                        if len(teile) > 3:
                            params["farbe2"] = teile[3]
                        params["hell"] = hell
                    if an and start_farbe:
                        teile = start_farbe.split(":")
                        params["sfarbe"], params["seffekt"], params["shell"] = teile[0], teile[1] if len(teile) > 1 else "fest", hell
                        if len(teile) > 2:
                            params["speriode"] = teile[2]
                        if len(teile) > 3:
                            params["sfarbe2"] = teile[3]
                    if an and takt > 1:
                        params["blinken"] = max(100, takt)
                    if an and wechsel:
                        params["wechsel"] = 1
                    try:
                        await self.box._post(f"/api/led/{led}", params)  # noqa: SLF001
                    except Exception as err:  # noqa: BLE001
                        self._notiz(f"LED {led} nicht gestellt: {err}")
                        self._led_gesendet.pop(led, None)
                        self._led_wieder()
                        continue
                    if led == LED_ALLE:
                        self._led_gesendet = {LED_ALLE: stand}
                    else:
                        self._led_gesendet[led] = stand
                if not self._led_nochmal:
                    return
        finally:
            self._led_laeuft = False

    def _led_wieder(self) -> None:
        """Ein LED-Befehl kam nicht an (schwaches WLAN der Box): in fuenf Sekunden noch einmal."""
        if self._led_timer is None:
            @callback
            def _nochmal(_jetzt) -> None:
                self._led_timer = None
                self._led_stellen()

            self._led_timer = async_call_later(self.hass, 5, _nochmal)

    # ------------------------------------------------------------------ Bettlampe

    def _bett_modus(self) -> str:
        """Was die Bettlampe in dieser Lage zeigen soll (Max' Ablauf vom 8.12.2026, Vorrang von oben)."""
        haupt = self.haupt and not self.sperre
        if self._ist("klingelt"):
            return "wecker"
        if self.wand_weg is not None and not self.licht_an:
            return "aus"                             # am Wandtaster ausgeschaltet: auch die Bettlampe
        if self.wecker == WECKER_LOESEN:
            return "wecker_notaus"
        if self.nach_wecker:
            return "nach_wecker"
        if self.nacht_szene:
            return "nacht"
        if not haupt:
            # alles aus: sie bleibt, solange ein Schalter falsch steht, und danach noch zwei Minuten
            jetzt, frist = _jetzt(), self.cfg["nachlauf_s"]
            nachlauf = any(um is not None and jetzt - um < frist for um in (self._haupt_aus_um, self._sperre_aus_um))
            if (self.sperre or nachlauf) and self.bett_stand not in ("nacht", "nachtlicht"):
                return "halten"
            # Am Tag am Taster eingeschaltet, obwohl der Hauptschalter noch aus ist: die Bettlampe leuchtet mit
            # (Max am 18.12.2026: "die Bettlampe ist nicht mehr angegangen" - erst nach dem Hauptschalter).
            return "licht" if self.licht_an and not self.spaet else "aus"
        if not self.licht_an and self.abend:
            return "abend"
        if not self.licht_an:
            return "wolken" if self.bett_taster else "aus"
        st = self._st("pc_status")
        if st is not None and st.state not in ("an", "angemeldet"):
            return "start"
        if self._ist("fenster"):
            return "abfahrt"
        # Beim Arbeiten und am Tag ist sie Licht: weiss, so hell wie das Hauptlicht (Max am 16.12.2026: "tagsueber
        # soll sie einfach mit dem Hauptlicht die Helligkeit bringen und nicht ausgehen"). Die Szene gibt es abends.
        if (self.automatik and self._ist("arbeitslicht")) or (self.cfg["bett_tag_licht"] and self.tag):
            return "licht"
        return "lava"

    def _szene_pct(self) -> int:
        """Die Helligkeit der Szene: wie das Hauptlicht - mit Automatik ihre eigene, feste Stufe.

        Mit Automatik folgte sie dem Hauptlicht erst nach unten bis zu ihrer Stufe; beim Wechsel in die
        gemuetliche Stufe ging sie darum hell an und dimmte dann schrittweise mit (Max am 15.12.2026: "die
        Bettlampe dimmt staendig hoch und runter, was gar keinen Sinn macht")."""
        return int(self.auto_hell) if self.automatik else max(1, self.licht_pct)

    @callback
    def _bett(self, neu: bool = False) -> None:
        lampe = self.cfg.get("bettlampe")
        if not lampe or not self.aktiv or self._dimmt or self.abwesend:
            return
        if self.musik and not self._ist("klingelt"):
            return                                   # Musikmodus: die Bettlampe gehoert Max allein
        if self._vorschau and not self._ist("klingelt"):
            return                                   # die Vorschau endet von selbst und stellt dann neu
        if self.haupt and not self.sperre and self.nacht_szene:
            self.nacht_szene = False                 # Hauptschalter ein: die Nachtszene vom Vorabend ist vorbei
        modus = self._bett_modus()
        if modus == "halten":
            return
        stand = self.bett_stand
        licht_pct = max(5, 5 * round(self.licht_pct / 5))    # als Licht: wie das Hauptlicht, in Fuenferschritten
        if modus == "nacht" and self.cfg["nacht_ablauf"]:
            modus = "nachtlicht"
        rot, segmente = self._abfahrt_segmente() if modus == "abfahrt" else (0, 0)
        stand_neu = modus + (f":{self._szene_pct()}" if modus == "lava" else f":{licht_pct}" if modus == "licht"
                             else f":{licht_pct}:{rot}" if modus == "abfahrt" else "")
        von_hand_aus = stand.startswith("hand:") and stand[5:] == modus
        if modus == "lava" and stand.startswith(modus + ":") and _jetzt() < self._bett_ruhe_bis:
            return                                   # eben gedimmt: der Wert steht schon
        neu = neu and not stand.startswith("hand:")
        if von_hand_aus or (stand_neu == stand and not neu):
            return
        # Den Stand zuerst merken: geht die Lampe gleich aus, war das von hier und nicht von Hand
        self.bett_stand = stand_neu
        self._merken()
        self._bett_rampe_nr += 1                     # was jetzt kommt, gilt - eine laufende Rampe hoert auf
        c = self.cfg
        if modus == "aus":
            self._ruf("light", "turn_off", {"entity_id": lampe})
        elif modus == "nachtlicht":
            self._bett_stellen(lampe, c["nachtlicht_hell"], color_temp_kelvin=c["warmweiss_k"])
        elif modus in ("wecker", "nach_wecker", "start"):
            self._bett_stellen(lampe, c[f"{modus}_hell"], color_temp_kelvin=c["warmweiss_k"])
        elif modus == "wecker_notaus":
            self._los_damit(self._bett_blinkmuster(lampe))
        elif modus == "licht" and stand.startswith("licht:") and not neu:
            self._bett_stellen(lampe, licht_pct)
        elif modus == "licht":
            self._bett_stellen(lampe, licht_pct, color_temp_kelvin=c["licht_k"])
        elif modus == "abfahrt":
            # Licht wie sonst - und die Segmente zaehlen die Zeit bis zur Abfahrt herunter
            frisch = neu or not stand.startswith("abfahrt:")
            self._los_damit(self._bett_abfahrt(lampe, licht_pct, rot, segmente, frisch, stand.split(":")[1:2] != [str(licht_pct)]))
        elif modus == "lava" and stand.startswith(modus + ":") and not neu:
            # die Szene laeuft schon, nur das Hauptlicht ist heller oder dunkler geworden
            self._bett_stellen(lampe, self._szene_pct())
        else:
            hell = {"lava": self._szene_pct(),
                    "wolken": c["wolken_hell"], "nacht": c["nacht_hell"], "abend": c["abend_hell"]}[modus]
            self._bett_stellen(lampe, hell, effect=c[f"szene_{modus}"])

    def _bett_stellen(self, lampe: str, hell: int, **mehr: Any) -> None:
        """Die Bettlampe auf eine Helligkeit bringen: brennt sie schon, dimmt sie hin statt zu springen.

        Max am 27.12.2026: "soll er hochdimmen und runterdimmen und nicht die Helligkeit setzen". Die Lampe
        kennt keine Uebergangszeit, darum faehrt Home Assistant die Rampe in kleinen Schritten (Takt
        bett_takt_s, Dauer bett_dimm_s). Farbe oder Szene gehen mit dem ersten Schritt. War sie aus, geht
        sie wie bisher gleich mit dem Zielwert an."""
        hell = max(1, int(hell))
        st = self.hass.states.get(lampe)
        von = _pct(st) if st is not None and st.state == "on" else 0
        dauer = float(self.cfg["bett_dimm_s"])
        self._bett_rampe_nr += 1
        if dauer <= 0 or not von or abs(hell - von) < 2:
            self._ruf("light", "turn_on", {"entity_id": lampe, "brightness_pct": hell, **mehr})
            return
        self._los_damit(self._bett_rampe(lampe, von, hell, mehr, dauer, self._bett_rampe_nr), lang=True)

    async def _bett_rampe(self, lampe: str, von: int, hell: int, mehr: dict[str, Any], dauer: float, nr: int) -> None:
        schritte = max(1, min(round(dauer / max(0.05, float(self.cfg["bett_takt_s"]))), abs(hell - von)))
        for i in range(1, schritte + 1):
            if nr != self._bett_rampe_nr:
                return                               # inzwischen gilt etwas anderes
            daten = {"entity_id": lampe, "brightness_pct": max(1, round(von + (hell - von) * i / schritte))}
            if i == 1:
                daten.update(mehr)
            try:
                await self.hass.services.async_call("light", "turn_on", daten, blocking=True)
            except Exception as err:  # noqa: BLE001
                self._notiz(f"Bettlampe dimmen gescheitert: {err}")
                return
            if i < schritte:
                await asyncio.sleep(dauer / schritte)

    async def _bett_abfahrt(self, lampe: str, hell: int, rot: int, segmente: int, frisch: bool, hell_neu: bool) -> None:
        """Die Bettlampe vor der Abfahrt: weisses Licht, die ersten "rot" Segmente von unten hellrot."""
        c = self.cfg
        try:
            if frisch:
                await self.hass.services.async_call("light", "turn_on", {
                    "entity_id": lampe, "color_temp_kelvin": c["licht_k"], "brightness_pct": hell}, blocking=True)
                self._abfahrt_rot = 0
            elif hell_neu:
                await self.hass.services.async_call("light", "turn_on", {"entity_id": lampe, "brightness_pct": hell}, blocking=True)
            if rot == self._abfahrt_rot or not rot:
                return
            unten = int(c["abfahrt_unten"]) <= 1
            nummern = [n if unten else segmente + 1 - n for n in range(1, rot + 1)]
            rest = [n for n in range(1, segmente + 1) if n not in nummern]
            if rest and self._abfahrt_rot <= 0:
                # Die Lampe schaltet Segmente ohne eigene Farbe ab (Max' Foto vom 18.12.2026): der Rest bekommt
                # das Weiss des Lichts ausdruecklich
                weiss = [round(x) for x in color_util.color_temperature_to_rgb(c["licht_k"])]
                await self.hass.services.async_call("govee_lokal", "segmente_setzen", {
                    "entity_id": lampe, "segmente": rest, "rgb_color": weiss}, blocking=True)
            await self.hass.services.async_call("govee_lokal", "segmente_setzen", {
                "entity_id": lampe, "segmente": nummern, "rgb_color": list(c["abfahrt_farbe"])[:3]}, blocking=True)
            self._abfahrt_rot = rot
            self._notiz(f"Abfahrt: {rot} von {segmente} Segmenten rot")
        except Exception as err:  # noqa: BLE001
            self._abfahrt_rot = -1
            self._notiz(f"Abfahrt-Segmente gescheitert: {err}")

    async def _bett_blinkmuster(self, lampe: str) -> None:
        """Wecker per Not-Aus beendet und er steckt noch: drei Reihen blinken rot auf warmweissem Grund."""
        try:
            await self.hass.services.async_call("light", "turn_on", {"entity_id": lampe, "brightness_pct": 100}, blocking=True)
            await self.hass.services.async_call(
                "govee_lokal", "blinkmuster",
                {"entity_id": lampe, "reihen": self.cfg["rote_reihen"], "farbe": [255, 0, 0],
                 "grundfarbe": [128, 85, 45], "grund_helligkeit": 100},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001
            self._notiz(f"Blinkmuster gescheitert: {err}")

    @callback
    def _bettlampe_gemeldet(self, event: Event) -> None:
        if self._vorschau:
            return                                   # die Probe-Szene ist keine Handbedienung
        alt, neu = event.data.get("old_state"), event.data.get("new_state")
        war, ist = (alt.state if alt else None), (neu.state if neu else None)
        if ist == "on":
            self._bett_hell = _pct(neu) or self._bett_hell
        if self.abwesend and ist == "on" and war != "on":
            self._abwesend_ruhe()                    # nicht da: die Bettlampe bleibt aus
        if not self._tut_was() or self.musik:
            return                                   # im Musikmodus ist jede Aenderung an ihr Max' Sache
        if war == "on" and ist == "off":
            if self.bett_stand not in ("aus", "") and not self.bett_stand.startswith("hand"):
                # von Hand ausgemacht (nicht von hier): so lassen, bis sich die Lage aendert
                self.bett_stand = "hand:" + self.bett_stand.split(":")[0]
                self.nach_wecker = self.nacht_szene = False
                self._merken()
        elif war == "off" and ist == "on" and self.bett_stand.startswith("hand:"):
            self.bett_stand = "hand-an"              # von Hand wieder eingeschaltet: sie folgt wieder
        # Ausgleich am Hauptlicht: faellt sie weg, wird es heller - kommt sie wieder, um denselben Betrag dunkler
        if war == "on" and ist != "on":
            self._spaeter("ausgleich", 5, self._ausgleich_geben)
        elif ist == "on" and war != "on":
            self._spaeter("ausgleich", 2, self._ausgleich_nehmen)
        self._neu(bett_neu=war in (None, "unavailable", "unknown") and ist in ("on", "off"))

    def _ausgleich_setzen(self, wert: int) -> None:
        if self.ausgleich != wert:
            self.ausgleich = wert
            self._merken()

    def _ausgleich_geben(self) -> None:
        if not self._tut_was() or self._ist("bettlampe") or self.ausgleich or not self.licht_an or self.automatik:
            return
        if self.bett_stand.replace("hand:", "").split(":")[0] != "lava":
            return
        pct = self.licht_pct
        neu = min(100, pct + round(self._bett_hell * float(self.anteil) / 100))
        if neu > pct and (licht := self.cfg.get("licht")):
            self._notiz(f"Bettlampe fehlt: Hauptlicht {pct} -> {neu} %")
            self._ausgleich_setzen(neu - pct)
            self._ruf("light", "turn_on", {"entity_id": licht, "brightness_pct": neu, "transition": 1})

    def _ausgleich_nehmen(self) -> None:
        if not self.ausgleich or not self._ist("bettlampe"):
            return
        betrag, licht = int(self.ausgleich), self.cfg.get("licht")
        self._ausgleich_setzen(0)
        if self._tut_was() and self.licht_an and not self.automatik and licht:
            neu = max(1, self.licht_pct - betrag)
            self._notiz(f"Bettlampe wieder da: Hauptlicht -> {neu} %")
            self._ruf("light", "turn_on", {"entity_id": licht, "brightness_pct": neu, "transition": 1})

    # ------------------------------------------------------------------ Einstellungen (Zahlen)

    def wert_setzen(self, key: str, wert: float) -> None:
        setattr(self, key, int(wert))
        self._merken()
        self._neu()

    def vorschau(self, szene: str, sekunden: float = 15) -> None:
        """Eine Szene kurz an der Bettlampe zeigen; danach steht wieder, was die Lage verlangt."""
        lampe = self.cfg.get("bettlampe")
        if not lampe or not self.aktiv:
            raise ValueError("Keine Bettlampe eingerichtet oder die Zimmersteuerung ist aus")
        if self._ist("klingelt") or self.wecker == WECKER_LOESEN:
            raise ValueError("Der Wecker hat die Bettlampe gerade")
        self._vorschau = True
        st = self.hass.states.get(lampe)
        hell = round((st.attributes.get("brightness") or 0) / 2.55) if st is not None and st.state == "on" else 0
        self._ruf("light", "turn_on", {"entity_id": lampe, "brightness_pct": max(hell, int(self.auto_hell)), "effect": szene})
        self._notiz(f"Vorschau: {szene}")
        self._spaeter("vorschau", max(3.0, min(60.0, float(sekunden))), self._vorschau_ende)

    def _vorschau_ende(self) -> None:
        if not self._vorschau:
            return
        self._vorschau = False
        if self.bett_stand.startswith("hand:"):      # sie war von Hand aus: wieder aus
            if lampe := self.cfg.get("bettlampe"):
                self._ruf("light", "turn_off", {"entity_id": lampe})
            return
        self._bett(neu=True)

    def einstellungen_lesen(self) -> dict[str, Any]:
        """Alle verstellbaren Werte, wie sie gerade gelten."""
        return {k: (getattr(self, k) if k in ("anteil", "auto_hell") else self.cfg.get(k)) for k in EINSTELLBAR}

    def einstellen(self, werte: dict[str, Any]) -> dict[str, Any]:
        """Werte im Betrieb verstellen. Unbekannte Namen und unpassende Werte sind ein Fehler - nichts wird geraten."""
        fertig: dict[str, Any] = {}
        for key, wert in werte.items():
            art = EINSTELLBAR.get(key)
            if art is None:
                raise ValueError(f"'{key}' laesst sich nicht einstellen")
            if art is bool:
                if not isinstance(wert, bool):
                    raise ValueError(f"'{key}' ist ein Schalter (true/false)")
            elif art is str:
                wert = str(wert).strip()
                if not wert:
                    raise ValueError(f"'{key}' darf nicht leer sein")
            elif art in (FARBE, FARBE_WECKER):
                wert = str(wert).strip().lower().lstrip("#")
                if not (wert in FARBEN or _HEX.fullmatch(wert) or (art == FARBE_WECKER and wert in ("bunt", "regenbogen"))):
                    raise ValueError(f"'{key}' braucht einen Farbnamen ({', '.join(FARBEN)}) oder rrggbb")
            elif isinstance(art[0], str):
                if wert not in art:
                    raise ValueError(f"'{key}' kennt nur {', '.join(art)}")
            else:
                typ, kleinst, groesst = art
                try:
                    wert = typ(float(wert))
                except (TypeError, ValueError) as err:
                    raise ValueError(f"'{key}' braucht eine Zahl") from err
                if not kleinst <= wert <= groesst:
                    raise ValueError(f"'{key}' muss zwischen {kleinst} und {groesst} liegen")
            fertig[key] = wert
        for key, wert in fertig.items():
            if key in ("anteil", "auto_hell"):
                setattr(self, key, wert)
            else:
                self.cfg[key] = wert
                self.einstellungen[key] = wert
        if fertig:
            self._notiz("eingestellt: " + ", ".join(f"{k}={v}" for k, v in fertig.items()))
            self._merken()
            self._neu()
            if any(k.startswith("szene_") for k in fertig) and not self._vorschau:
                self._bett(neu=True)                 # laeuft diese Szene gerade, gleich die neue zeigen
        return self.einstellungen_lesen()


# ---------------------------------------------------------------------------
# Aktion: Einstellungen lesen und verstellen (das Programm "Zimmer-Einstellungen" am PC ruft sie)
# ---------------------------------------------------------------------------

DIENST_EINSTELLEN = "zimmer_einstellen"
DIENST_CHILL = "zimmer_chill_knopf"


def zimmer_dienste(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, DIENST_EINSTELLEN):
        return

    async def einstellen(call: ServiceCall) -> ServiceResponse:
        zimmer = [o.zimmer for o in hass.data.get(DOMAIN, {}).values() if getattr(o, "zimmer", None) is not None]
        if len(zimmer) != 1:
            raise HomeAssistantError("Es ist keine (oder mehr als eine) Zimmersteuerung eingerichtet")
        try:
            if szene := call.data.get("vorschau"):
                zimmer[0].vorschau(str(szene), call.data.get("vorschau_s", 15))
            werte = zimmer[0].einstellen(dict(call.data.get("werte") or {}))
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        return {"einstellungen": werte} if call.return_response else None

    hass.services.async_register(
        DOMAIN, DIENST_EINSTELLEN, einstellen, vol.Schema({vol.Optional("werte"): dict, vol.Optional("vorschau"): str,
                                               vol.Optional("vorschau_s"): vol.All(vol.Coerce(float), vol.Range(min=3, max=60))}),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def chill_knopf(call: ServiceCall) -> ServiceResponse:
        zimmer = [o.zimmer for o in hass.data.get(DOMAIN, {}).values() if getattr(o, "zimmer", None) is not None]
        if len(zimmer) != 1:
            raise HomeAssistantError("Es ist keine (oder mehr als eine) Zimmersteuerung eingerichtet")
        ergebnis = zimmer[0].chill_knopf(call.data.get("dauer_s"))
        return {"ergebnis": ergebnis} if call.return_response else None

    hass.services.async_register(
        DOMAIN, DIENST_CHILL, chill_knopf,
        vol.Schema({vol.Optional("dauer_s"): vol.All(vol.Coerce(float), vol.Range(min=10, max=3600))}),
        supports_response=SupportsResponse.OPTIONAL,
    )


def abwesend(hass: HomeAssistant) -> bool:
    """Ist Max als abwesend gemeldet? Dann ruhen auch Weckablauf, Ersatz-Wecken und der Strom der Saeule."""
    return any(getattr(getattr(obj, "zimmer", None), "abwesend", False) for obj in hass.data.get(DOMAIN, {}).values())
