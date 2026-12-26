"""Konstanten der HA-Wecker-Integration."""

DOMAIN = "ha_wecker"

# Geraetetyp eines Konfigurationseintrags
CONF_TYP = "typ"
TYP_WECKER = "wecker"
TYP_SAEULE = "saeule"
TYP_GARAGE = "garage"      # Garagen-ESP "VAN206 LS" an der Lichtschranke, siehe garage.py
TYP_BOX = "box"            # Schaltbox (ESP32-S3): Hauptschalter, Starttaster, Not-Aus, siehe box.py
TYP_KALENDER = "kalender"  # Kalender-App auf dem Handy ueber das Add-on Kalender-Bruecke, siehe kalender.py

# Kalender (kalender.py). Die Adresse ist die des Add-ons "Kalender-Bruecke" auf demselben Rechner:
# 127.0.0.1, nicht "localhost" - das loest im Kern von Home Assistant nach IPv6 auf, und dort hoert
# der durchgereichte Port nicht (am 12.12.2026 an einem anderen Add-on gemessen).
CONF_SCHLUESSEL = "schluessel"
KALENDER_ADRESSE = "http://127.0.0.1:8130"
KALENDER_KENNUNG = "kalender_bruecke"   # unique_id: es gibt nur einen Stand, also nur einen Eintrag
KALENDER_STATUS_S = 60                  # /status
KALENDER_LISTEN_S = 300                 # Termine, Schichten, Aufgaben - und sofort bei neuem Stand
KALENDER_NACHFASSEN_S = 60              # nach einem Auftrag noch einmal nachsehen
BOX_ABFRAGE_S = 15

# Signalsaeule (Raspberry Pi Pico W, frueher Arduino UNO R4 WiFi). Sie schiebt jede Aenderung ueber den
# Ereignisstrom, die Abfrage ist nur die Rueckfallebene.
CONF_HOST = "host"
SAEULE_ABFRAGE_S = 15
# So lange darf die Saeule stumm sein, ohne dass eine Betriebsart aus Home
# Assistant endet. Ihr Funk ist schwach (-85 dBm), Aussetzer von 15 s sind
# Alltag; abends nimmt ihr der Stromplan fuer Stunden den Strom. Dazwischen
# liegt diese Grenze.
SAEULE_WEG_MAX_S = 180
MODUS_AUTO = "auto"
MODUS_MANUELL = "manuell"
# Dritte Betriebsart, die es nur in Home Assistant gibt: die Saeule zeichnet
# die Ampel der Garage nach (siehe ampel.py). Am Geraet selbst steht sie
# dabei auf "manuell" - die Stufen werden einzeln gestellt.
MODUS_AMPEL = "ampel"
# Vierte Betriebsart, ebenfalls nur hier: die Saeule als Werkstattanzeige des
# 3D-Druckers (siehe drucker.py). Am Geraet steht sie dabei auf "manuell".
MODUS_DRUCKER = "drucker"
STATUS_STANDARD = "ruhe"
# Blinken von Hand (2.19.0): je Lampe ein Schalter "blinkt" und ein Takt in ms
# (Periode, halb an, halb aus). Getaktet wird in der Saeule; der Takt selbst
# ist eine Einstellung in Home Assistant und wird hier gemerkt.
BLINK_TAKT_STANDARD_MS = 1000
BLINK_TAKT_MIN_MS = 200
BLINK_TAKT_MAX_MS = 10000
# Rolle eines Ausgangs in /api/state: "stufe" gehoert zur Saeule und folgt dem
# Status, "warn" ist die Blitz-Warnleuchte, "ton" der Tongeber - die beiden
# letzten haengen an keiner Choreografie und haben eigene Schalter.
ROLLE_STUFE = "stufe"
ROLLE_WARN = "warn"
ROLLE_TON = "ton"
# Seit Firmware 1.26.0 haengt am fuenften Ausgang statt der Warnleuchte die
# LED des Not-Halt-Tasters; der Taster selbst steht als "nothalt" in /api/state.
ROLLE_NOTHALT = "nothalt"
# Farbe eines Ausgangs, wie die Saeule sie ab Firmware 1.3.0 meldet. Damit
# findet die Integration "rot", ohne die Relaisnummer zu kennen.
FARBE_GRUEN = "gruen"
FARBE_ORANGE = "orange"
FARBE_ROT = "rot"
FARBE_HINWEIS = "hinweis"

# Betriebsart "Ampel" (siehe ampel.py). Zeiten in Millisekunden, je Periode
# (halb an, halb aus).
# Die Zwischenphasen einer deutschen Ampel (Wechsellichtzeichen nach StVO),
# Zeiten nach RiLSA fuer 50 km/h: gruen -> gelb -> rot, rot -> rot+gelb ->
# gruen. Rot und Gelb zugleich ist das, was die deutsche Ampel von den
# meisten anderen unterscheidet.
AMPEL_GELB_MS = 3000             # Gelbzeit
AMPEL_ROT_GELB_MS = 1000         # Rot und Gelb zusammen
AMPEL_STEHT_MS = 1000            # so lange steht ein Vollbild beim Vorfahren

# Betriebsart "Drucker" (siehe drucker.py)
DRUCKER_VORLAUF_MS = 250         # je Lampe beim Selbsttest zur Eroeffnung
DRUCKER_ENDSPURT_MIN = 5.0       # ab hier ist der Druck im Endspurt
DRUCKER_ENDSPURT_PROZENT = 97    # ... und ab diesem Fortschritt (seit 2.73.0 beides zugleich)
DRUCKER_FERTIG_MAX_S = 900       # so lange ruft die Saeule zum Abholen
DRUCKER_WEG_MAX_S = 1800         # so lange gilt ein verschwundener Druck als Stoerung
DRUCKER_FEUCHT_AB = 4           # Feuchtigkeitsindex des AMS, ab dem es im Attribut steht
DRUCKER_BLITZ_MS = 400           # faengt ein Druck von selbst an: alle Stufen einmal kurz an
# Die Takte der Bildsprache (Periode in ms, halb an, halb aus). Getaktet wird
# in der Saeule (Firmware 1.15.0), hier stehen nur die Zahlen.
DRUCKER_WELLE_MS = 1800          # eine Welle hinauf (heizt) oder hinunter (kuehlt)
DRUCKER_WECHSEL_MS = 700         # zwei Lampen im Wechsel: die Maschine fahert hin und her
DRUCKER_EILIG_MS = 400           # schnelles Blinken: gleich soweit, oder Material laeuft
DRUCKER_RUF_MS = 600             # die Hinweisleuchte ruft: komm jetzt
DRUCKER_FEHLER_MS = 500          # rot blinkt: etwas stimmt nicht
DRUCKER_TUER_MS = 300            # rot hektisch: es laeuft, aber es steht offen
DRUCKER_STILL_MS = 1500          # langsamer Wechsel: keine Auskunft

# Garagen-ESP: schiebt jede Aenderung ueber den Ereignisstrom, Abfrage ist Rueckfallebene
GARAGE_ABFRAGE_S = 15

# Quittungston beim Umschalten auf die Betriebsart "Ampel". Das Muster steht
# in der Firmware der Saeule (ab 1.5.0: 400 ms Ton, 500 ms Pause, 800 ms Ton),
# nicht hier - Home Assistant ruft /api/piep ohne Angabe und bekommt damit,
# was am Geraet eingestellt ist.

SIGNAL_UPDATE = DOMAIN + "_update_{}"
SIGNAL_WECKER_ALLE = DOMAIN + "_wecker_alle"     # irgendein Wecker hat sich gemeldet
SIGNAL_ABLAUF = DOMAIN + "_ablauf_{}"            # Weckablauf eines Weckers

STORAGE_VERSION = 1

# Weckablauf (siehe ablauf.py): haengt am Wecker, steuert Hauptlicht und Saeule
CONF_HAUPTLICHT = "hauptlicht"          # dimmbare light-Entitaet; leer = keines
CONF_ABLAUF = "ablauf"                  # JSON mit Zeitbloecken; leer = Standardablauf

# Strom fuer die Saeule (siehe strom.py): schaltbare Steckdose, die kurz vor
# dem Weckruf angeht und abends wieder aus
CONF_STROM = "strom"                    # switch-Entitaet; leer = kein Schalten
CONF_STROMPLAN = "stromplan"            # JSON mit Vorlauf und Ausschaltzeiten
PROTOKOLL_MAX = 40                      # so viele Schritte bleiben sichtbar
PROBELAUF_VORLAUF_S = 60                # Probelauf: so lange bis zum "Klingeln"
PROBELAUF_KLINGELT_S = 30               # ... und so lange, bis er "beendet" wird
ABLAUF_MAX_S = 7200                     # Sicherheitsnetz: so lange wartet ein
                                        # Lauf hoechstens auf das Beenden

# Der Taster am Hauptlicht (siehe morgen.py). Der Shelly Dimmer meldet seine
# Druecke als event-Entitaet; ob er das Licht selbst schaltet oder nicht,
# steht in einem input_select ("normal", "halten", "weiterleiten"), das ein
# Skript auf dem Dimmer liest.
CONF_TASTER_MODUS = "taster_modus"      # input_select-Entitaet; leer = kein Taster
CONF_TASTER_EVENT = "taster_event"      # event-Entitaet des Tasters; leer = keiner
TASTER_NORMAL = "normal"                # Taster und Licht verbunden
TASTER_HALTEN = "halten"                # kurz schaltet nur ein, nie aus
TASTER_WEITERLEITEN = "weiterleiten"    # Taster vom Licht getrennt, Druecke gehen an HA
TASTER_KURZ = "single_push"             # das Ereignis, auf das die Morgenphase hoert

# Morgenphase nach dem Beenden des Weckrufs (siehe morgen.py)
MORGEN_LICHT_PROZENT = 50               # so hell bleibt das Licht nach dem Beenden
MORGEN_LICHT_NACH_TASTER_S = 60         # Taster gedrueckt: so lange bleibt das Licht noch an
MORGEN_NACH_AUSFAHRT_S = 10             # Auto ausgefahren: so lange noch, dann Licht und Saeule aus
MORGEN_MAX_S = 4 * 3600                 # spaetestens dann ist die Morgenphase vorbei
MORGEN_SAEULE_TAKT_S = 20               # so oft sieht die Morgenphase nach, ob die Ampel steht

# Die Farbe der vierten Stufe, wie die Saeule sie in /api/state nennt
FARBE_HINWEIS = "hinweis"
