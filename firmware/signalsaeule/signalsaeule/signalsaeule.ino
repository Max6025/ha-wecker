/*
  Signalsaeule - Arduino UNO R4 WiFi
  ---------------------------------------------------------------------------
  Rittal Signalsaeule SZ 2372.02.0 mit vier Leuchtelementen und einer
  Blitz-Warnleuchte, geschaltet ueber MOSFET-Leistungsstufen (aktiv HIGH).
  Die Saeule haengt im WLAN, zeigt ein eigenes Web-Dashboard und bietet
  dieselbe HTTP-Schnittstelle, die die Home-Assistant-Integration
  "HA Wecker" schon fuer die Relaisbox spricht (Geraetetyp "saeule").

  Ausgaenge (Stromlaufplan SIG-R4-E, Blatt 9)

  Belegung seit 1.28.0 (11.12.2026, neuer UNO R4, von Max so verdrahtet):

    D2  H1  gruen   Stufe 1
    D3  H2  orange  Stufe 2
    D4  H3  rot     Stufe 3
    D5  H4  Hinweis Stufe 4
    D6  Tongeber (1-Kanal-Relais)
    D7  H5  Blitz-Warnleuchte (wieder da)

  Bis 1.27.0 lagen die Stufen auf D3-D6, der Tongeber auf D7 und auf D2 erst
  die Warnleuchte, dann (1.26.0) die LED eines Not-Halt-Tasters. Den Not-Halt
  hat die Saeule seit 1.27.0 nicht mehr: Taster und LED sitzen an der
  Schaltbox. Die Nummern 1-6 in /api/state sind dieselben geblieben.

  Update ueber Funk (seit 1.27.0): POST /api/update?url=http://<rechner>/x.ota
  - der WLAN-Prozessor laedt die Datei, prueft sie und spielt sie auf.
  Werkzeug dazu: firmware/signalsaeule/funkupdate.sh

  Klemmleiste an der Saeule (Stand 16.11.2026, Cat-Kabel)

    0  Minus              weiss (gruenes Paar)
    1  LED gruen          gruen (gruenes Paar)
    2  LED orange         braun (braunes Paar)
    3  LED rot            weiss (braunes Paar)
    4  Hinweisleuchte     blau
    5  Ton                orange

  Die Module ziehen bei HIGH durch (F5305S, P-Kanal, schaltet im Pluspfad).
  Kein Oeffner, kein Ruhestromprinzip - fehlt die Steuerung, ist alles dunkel.

  Stiller Start (seit 1.2.0)

  Die Saeule haengt an einer schaltbaren Steckdose, die kurz vor dem Weckruf
  angeht. Darum bleibt beim Einschalten alles dunkel: keine Startanimation,
  keine Matrix, kein gemerkter Status. Erst was Home Assistant schickt - der
  Vorlauf eine Minute vor dem Weckruf - laesst etwas leuchten. Vorher darf in
  einem Schlafzimmer nichts angehen. Ausserhalb dieses Fensters fuehrt sie
  beim Start normal vor und steht danach auf Auto. Die Uhrzeit holt sie sich
  per NTP (RUHE_VON_UHR / RUHE_BIS_UHR). Ist die Zeit nicht zu holen, weil
  das WLAN fehlt, bleibt die Saeule nicht dunkel: nach 20 s zeigt die Matrix
  einen Punkt unten links ("ich lebe, mir fehlt das Netz"), nach 90 s kommt
  das gruene Grundbild dazu, und kommt die Uhrzeit spaeter doch und es ist
  wirklich Nacht, geht beides sofort wieder aus (ab 1.16.0).

  Betriebsart

    auto     ein Status treibt die Saeule. Jeder Wechsel wird angesagt
             (Aufbau, Abbau, Einrasten), danach steht das Bild des Status.
    manuell  jede Leuchte wird einzeln geschaltet und bleibt so stehen.

  Der Tongeber haengt an gar nichts: er piept, solange Strom drauf ist, und
  wird nur ueber seinen eigenen Schalter an- und ausgeschaltet. Weder Status
  noch Testmodus noch Startablauf nehmen ihn mit, und gemerkt wird er auch
  nicht - nach einem Stromausfall ist er aus. Eine Saeule, die beim Booten
  um Viertel vor fuenf losschreit, weckt das halbe Haus.

  Die Warnleuchte haengt an keiner Choreografie: sie hat einen eigenen
  Schalter und gilt in beiden Betriebsarten. Mitgenommen wird sie von zweierlei:
  vom Testmodus und vom Status Alarm. Beim Alarm geht sie erst an, wenn das
  Alarmbild wirklich laeuft - also wenn Rot und Hinweisleuchte im Wechsel
  blinken, nicht schon waehrend der Ansage - und bleibt dann dauerhaft an.
  Verlaesst die Saeule den Alarm, bekommt sie wieder den Stand von vorher.

  Haengt die Hauptschleife laenger als 90 s, startet der Zeitgeber das Geraet
  neu (Wachhund in Software, ab 1.19.0). Warum die Saeule hochgekommen ist,
  steht danach in /api/state unter "start_grund": "Strom" (eingesteckt),
  "Unterspannung" (das Netzteil!), "Software" (der Wachhund), "WDT", "Stapel".

  HTTP (Port 80)
    GET  /                          Dashboard
    GET  /api/state                 Zustand als JSON
    GET  /api/ping                  {"ok":true}
    GET  :8081/api/events           Ereignisstrom (SSE), bei jeder Aenderung
    POST /api/relais/6?an=1&blinken=1000   der Tongeber im Takt (ms, halb an,
                                    halb aus; ohne "blinken" Dauerton)
    POST /api/relais/<nr>?an=1|0    eine Leuchte schalten (Stufe -> manuell),
                                    Nr. 6 ist der Tongeber
    POST /api/stufen?gruen=1&orange=900:300&rot=900:600   alle Stufen in einem
                                    Zug (-> manuell). Wert 1 heisst dauerhaft
                                    an, eine groessere Zahl ist eine
                                    Blinkperiode in ms, und was nach dem
                                    Doppelpunkt steht, ist der Versatz in der
                                    Periode: damit laufen drei Lampen als
                                    Welle, und zwei blinken im Wechsel.
    POST /api/modus?modus=auto|manuell
    POST /api/status?status=ruhe|hinweis|achtung|stoerung|alarm  (-> auto)
    POST /api/piep?muster=400,500,800   Hinweiston: Dauern in ms, abwechselnd
                                      Ton und Pause (erste Zahl ist ein Ton)
  POST /api/test?an=1|0           Testmodus
    POST /api/neustart              Geraet neu starten (Antwort zuerst)
    POST /api/funk                  Funklage am Standort messen: Scan, die
                                    Liste der Netze kommt seriell, die Zahlen
                                    stehen danach in /api/state unter "funk"
    POST /api/diagnose              Selbstdiagnose starten
    POST /api/alarm/stop            alles aus, Betriebsart manuell
*/

#include "ArduinoGraphics.h"
#include "Arduino_LED_Matrix.h"
#include <WiFiS3.h>
#include "FspTimer.h"
#include <OTAUpdate.h>
#include "arduino_secrets.h"
#include "seite.h"

#ifdef TEST_SPAETE_VERBINDUNG
static const char* VERSION  = "1.28.0-test";
#else
static const char* VERSION  = "1.30.0";
#endif
static const char* HOSTNAME = "signalsaeule";
static const uint16_t SSE_PORT = 8081;

// Alle Typen stehen vor der ersten Funktion: arduino-cli setzt seine erzeugten
// Prototypen vor die erste Funktionsdefinition, und die muessen Status,
// Leuchte, DiagPunkt und Phase schon kennen.
enum Status { RUHE = 0, HINWEIS, ACHTUNG, STOERUNG, ALARM, KREUZ, BLINKER, STATUS_ANZAHL };

static const char* STATUS_ID[]   = {"ruhe", "hinweis", "achtung", "stoerung", "alarm",
                                    "kreuz", "blinker"};
static const char* STATUS_NAME[] = {"Ruhe", "Hinweis", "Achtung", "St\xc3\xb6rung", "Alarm",
                                    "Kreuzwechsel", "Blinker"};

// Was ein Ausgang ist. "stufe" gehoert zur Saeule und folgt dem Status,
// "warn" ist die Blitz-Warnleuchte, "ton" der Tongeber - die beiden letzten
// haengen an keiner Choreografie und haben eigene Schalter.
enum Rolle { R_STUFE = 0, R_WARN, R_TON, R_NOTHALT };
static const char* ROLLE_ID[] = {"stufe", "warn", "ton", "nothalt"};

struct Leuchte {
  uint8_t nr;            // Nummer bleibt stabil, HA haengt daran
  uint8_t pin;
  const char* name;
  Rolle rolle;
  // Welche Farbe wirklich im Gehaeuse steckt. Steht im JSON, damit Home
  // Assistant die Ampel der Garage nachzeichnen kann, ohne Relaisnummern
  // zu raten: es fragt nach "rot", nicht nach Nummer drei.
  const char* farbe;
};

struct DiagPunkt {
  const char* name;
  int8_t ok;             // 1 in Ordnung, 0 Fehler, -1 nur ein Hinweis
  char text[52];
};

enum Phase { PH_START, PH_WLAN, PH_VORFUEHREN, PH_BETRIEB };

// Nachtruhe: in diesem Fenster kommt die Saeule still hoch - keine Leuchte,
// keine Matrix, Betriebsart manuell. Draussen fuehrt sie beim Start vor und
// steht danach auf Auto. Der Wecker klingelt um fuenf, die Steckdose geht um
// 4:55 an: in einem Schlafzimmer darf da nichts leuchten.
static const uint8_t RUHE_VON_UHR = 3;
static const uint8_t RUHE_BIS_UHR = 7;

// Rueckfalladresse, wenn der Router keine hergibt (siehe adressePruefen).
// Es ist die Adresse, die die Saeule ohnehin seit Wochen hat; Home Assistant
// und die Werkzeuge kennen sie.
#define FEST_IP       192,168,1,81
#define FEST_GATEWAY  192,168,1,1
#define FEST_MASKE    255,255,255,0
#define FEST_DNS      192,168,1,1
static const char* FEST_IP_TEXT = "192.168.1.81 fest";
static const uint8_t DHCP_VERSUCHE_BIS_FEST = 3;
static uint8_t dhcpFehl = 0;          // so oft kam keine Adresse
static bool adresseFest = false;      // ... und seitdem gilt die feste

// Die Betriebsphase liest auch die Zeitgeber-Unterbrechung, darum steht sie
// hier oben bei den uebrigen Grundgroessen.
static Phase phase = PH_START;
static uint32_t schleifeBegann = 0;
static uint16_t schleifeMax = 0;        // laengster Schleifendurchlauf in ms

// Warum ist die Saeule hochgekommen? Der RA4M1 schreibt es in drei Register,
// und das ist die Antwort auf die Frage, die am 21.11.2026 nicht zu klaeren
// war: haengt sie, oder bekommt sie am Netzteil zu wenig Spannung? "Strom
// eingesteckt" (PORF), "Unterspannung" (LVD, also das Netzteil), "Software"
// (SWRF, also unser Wachhund) und "Watchdog" sind damit zu unterscheiden,
// ohne dass jemand daneben stehen und zusehen muss.
static char startGrund[64] = "unbekannt";
static uint16_t startRoh = 0;

static void startGrundLesen() {
  const uint8_t r0 = R_SYSTEM->RSTSR0;
  const uint16_t r1 = R_SYSTEM->RSTSR1;
  const uint8_t r2 = R_SYSTEM->RSTSR2;
  startRoh = (uint16_t)((r0 << 8) | (r1 & 0xFF));
  char* p = startGrund;
  const char* ende = startGrund + sizeof(startGrund) - 1;
  *p = 0;
  auto dazu = [&](const char* text) {
    if (p != startGrund && p < ende) *p++ = '+';
    while (*text && p < ende) *p++ = *text++;
    *p = 0;
  };
  if (r0 & 0x01) dazu("Strom");            // PORF: Netz eingesteckt
  if (r0 & 0x0E) dazu("Unterspannung");    // LVD0/1/2: zu wenig Spannung
  if (r0 & 0x80) dazu("Tiefschlaf");
  if (r1 & 0x01) dazu("IWDT");
  if (r1 & 0x02) dazu("WDT");
  if (r1 & 0x04) dazu("Software");         // SWRF: unser Wachhund
  if (r1 & 0x100) dazu("RAM-Paritaet");
  if (r1 & 0x200) dazu("RAM-ECC");
  if (r1 & 0x1000) dazu("Stapel");
  if (!(r2 & 0x01)) dazu("Kaltstart");
  if (p == startGrund) dazu("Taster oder unbekannt");
  // Die Flags bleiben sonst stehen und der naechste Start erbt sie: erst
  // bestaetigen, dass sie gesetzt sind, dann mit 0 loeschen.
  if (r0) R_SYSTEM->RSTSR0 = 0;
  if (r1) R_SYSTEM->RSTSR1 = 0;
  Serial.print("Start: ");
  Serial.println(startGrund);
}

// Ein Wachhund in Software, im Zeitgeber - der laeuft alle 10 ms und bemerkt
// darum auch das, was die Hauptschleife nicht mehr bemerken kann. Am
// 21.11.2026 stand die Saeule solo am Netzteil im WLAN (Ping ging), hatte
// aber keinen Server mehr offen: der Hauptprozessor war stehengeblieben, und
// ohne Kabel war nichts zu machen. Danach darf das nicht mehr vorkommen.
//
// Die Frist war erst 90 s, weil der WLAN-Aufbau zehn Sekunden blockiert, die
// Zeitsuche neun, die Anmeldung bis fuenfzehn und der Funkscan rund zehn.
// Besser ist, diese Wartezeiten **anzumelden** (`wdFrisch()`): dann trifft
// der Wachhund nur das, was wirklich steht, und darf viel schneller
// zuschlagen. Am 21.11.2026 gemessen: an ihrem neuen Platz hat die Saeule
// -89 dBm und bleibt dabei etwa jede zweite Minute im Funkstapel stehen -
// mit 45 s Frist ist sie nach gut einer Minute wieder da statt nach zweieinhalb.
static const uint32_t WD_FRIST_MS = 45000;
static volatile bool wdScharf = false;

// Eine lange, aber erlaubte Wartezeit anmelden: der Wachhund zaehlt neu.
static void wdFrisch() {
  schleifeBegann = millis();
}

// Zwischen Stapel und Haufen liegen auf diesem Geraet nur wenige Kilobyte
// (die Selbstdiagnose nennt unter 2000 Byte eine Beanstandung). Reisst der
// Abstand, stuerzt die Saeule mitten in einer Antwort ab. Ein sauberer
// Neustart ist besser, und der Zaehler sagt hinterher, dass es daran lag.
static const int RAM_NOT_BYTES = 1200;
static uint16_t ramNeustarts = 0;
static int freierRam();     // vorab

static void ramPruefen() {
  if (freierRam() >= RAM_NOT_BYTES) return;
  ramNeustarts++;
  Serial.print("Nur noch ");
  Serial.print(freierRam());
  Serial.println(" Byte frei - Neustart, bevor es kracht");
  Serial.flush();
  NVIC_SystemReset();
}
// Neustart auf Zuruf. Am 21.11.2026 half nur noch der Stecker, weil es keinen
// Weg gab, die Saeule aus der Ferne neu zu starten - und am Netzteil steht
// sie nicht neben dem Rechner. Antwort zuerst, Neustart danach (sonst kommt
// beim Aufrufer nichts an), und der Grund steht hinterher in "start_grund".
static bool neustartWunsch = false;
static uint32_t neustartAb = 0;

// Update ueber Funk. Der WLAN-Prozessor (ESP32-S3) laedt eine .ota-Datei von
// einer http-Adresse im eigenen Netz, prueft ihre Pruefsumme und spielt sie
// auf den Hauptprozessor - danach startet die Saeule mit der neuen Fassung.
// Antwort zuerst, Arbeit danach (wie beim Neustart). Scheitert ein Schritt,
// laeuft die alte Fassung weiter, und Schritt und Zahl stehen in /api/state
// unter "update". Der Wachhund ist solange aus: das Laden blockiert, und ein
// Neustart mitten im Aufspielen waere das Duemmste, was passieren kann.
static OTAUpdate ota;
static const char UPDATE_DATEI[] = "/update.bin";
static char updateUrl[161] = "";
static bool updateWunsch = false;
static uint32_t updateAb = 0;
static const char* updateStand = "bereit";   // bereit, laeuft, fehler
static const char* updateSchritt = "";
static int updateCode = 0;

#include <time.h>

// Die Uhrzeit holt das WLAN-Modul selbst per NTP; WiFi.getTime() gibt sie als
// Sekunden seit 1970 in UTC. Die Zeitzone rechnen wir dazu - eine Zeitzonen-
// datenbank hat der Arduino nicht.
static unsigned long zeitEpoch = 0;      // zuletzt geholte Zeit (UTC), 0 = keine
static unsigned long zeitEpochMs = 0;    // millis() in dem Moment, als sie kam
static int8_t zeitStunde = -1;           // lokale Stunde beim Holen, -1 = unbekannt
// Kam die Saeule still hoch, weil die Zeit fehlte (nicht, weil es wirklich
// Nacht war)? Dann wird die Vorfuehrung nachgeholt, sobald die Zeit da ist -
// aber nur, solange niemand etwas gestellt hat.
static bool stillGestartet = false;
static bool unberuehrt = true;
static unsigned long zeitVersuch = 0;

// Ohne WLAN gibt es keine Uhrzeit, und eine unbekannte Uhrzeit galt als
// Nachtruhe: keine Leuchte, keine Matrix, Betriebsart manuell. Die Saeule
// stand damit **fuer immer dunkel** da, sobald das WLAN nicht zu haben war -
// und sah aus wie ein Geraet ohne Strom. Am 21.11.2026 genau so passiert:
// von 11:23 bis 15:07 war sie weg, und erst am USB-Kabel kam sie wieder.
//
// Darum zwei Stufen, wenn die Zeit fehlt. Nach KEIN_NETZ_MATRIX_MS zeigt die
// Matrix, dass das Geraet lebt und nur das Netz fehlt (ein Punkt unten links,
// zwoelf mal acht Leuchtpunkte stoeren niemanden). Nach KEIN_NETZ_BILD_MS
// kommt das Grundbild dazu - gruen, ohne Vorfuehrung. Die Abwaegung: die
// Steckdose der Saeule ist nachts aus, wer also Strom hat und keine Uhr
// kennt, steht fast immer im Tag. Und kommt die Zeit doch noch und es ist
// wirklich Nacht, geht alles sofort wieder aus (nachholenPruefen).
static const unsigned long KEIN_NETZ_MATRIX_MS = 20000;
static const unsigned long KEIN_NETZ_BILD_MS   = 90000;
static unsigned long ohneNetzSeit = 0;      // ab wann ohne Uhrzeit, 0 = nie
static bool ohneNetzBild = false;           // Grundbild steht schon

// WLAN-Versuche. Der Koprozessor des R4 verschluckt sich: nach mehreren
// Fehlversuchen hilft nur, ihn ganz abzuschalten und neu anzufangen.
// Verbunden zu sein heisst nicht, erreichbar zu sein. Am 18.11.2026 stand
// die Saeule mit IP im Netz und antwortete auf nichts; seit dem schlechten
// Funk (eigenes Netz nur einmal in Reichweite, -81 bis -83 dBm, ein
// Fremdnetz auf demselben Kanal 10 dB stuerker, 21.11.2026) ist damit
// dauerhaft zu rechnen. Home Assistant fragt alle 15 s /api/state ab und
// haelt den Ereignisstrom offen - bleibt es STILLE_MS lang ganz still,
// stimmt etwas nicht, und zwar unabhaengig davon, was WiFi.status() sagt.
// Dann wird die Verbindung von Grund auf neu gemacht.
static const unsigned long STILLE_MS = 180000;      // drei Minuten ohne Anfrage
static const unsigned long STILLE_PAUSE_MS = 120000; // und hoechstens alle zwei
// 19.12.2026: die Saeule verschwand mehrmals taeglich bei gutem Empfang (-70 dBm) schlagartig aus dem Netz und
// kam erst nach Strom aus/an wieder (Max: "das nervt, das darf nicht sein"). Zwei Luecken:
// 1. Ein offener Ereignisstrom galt als Lebenszeichen. Ein toter Socket meldet aber weiter "verbunden" - der
//    Wachhund schlug dann nie an. Jetzt zaehlen nur echte Anfragen (Home Assistant fragt alle 15 s).
// 2. WiFi.end() war selbst der Schaden. Am Tisch gemessen (19.12.2026, 10:18): nach dem Wachhund mit WiFi.end()
//    war die Saeule wieder im WLAN (Ping ging), ihre Server nahmen aber keine Verbindung mehr an ("refused") -
//    und jeder weitere WiFi.end() aenderte daran nichts. Erst AT+RESET brachte sie zurueck: der Baustein
//    startet ganz neu und nimmt das Board mit (Kaltstart, nach rund 45 s wieder erreichbar).
//    Seit 1.29.1 darum: Stille allein loest nichts mehr aus, solange das Netz geht (Home Assistant darf auch
//    einmal weg sein). Geht das Netz nicht, oder bleibt es eine halbe Stunde still: voller Neustart.
static const unsigned long STILLE_LANG_MS = 1800000;
static unsigned long stilleSeit = 0;        // seit wann fragt niemand (trotz laufendem Netz)
static uint16_t stilleGeprueft = 0;         // so oft war es still, das Netz ging aber
static uint8_t stilleFolge = 0;             // Wachhund in Folge, ohne dass dazwischen jemand fragte
static uint16_t wlanHart = 0;               // so oft wurde der WLAN-Baustein ganz neu gestartet
static char wlanFw[12] = "";                // Firmware des WLAN-Bausteins (fuer /api/state)
static unsigned long letzteAnfrage = 0;     // wann zuletzt jemand etwas wollte
static unsigned long stilleZuletzt = 0;     // wann der Wachhund zuletzt anschlug
static uint16_t stilleNeustarts = 0;

static const uint8_t WLAN_FEHL_BIS_NEUSTART = 6;   // gut drei Minuten ohne Verbindung
static uint16_t wlanVersuche = 0;
static uint16_t wlanNeustarts = 0;
static uint8_t  wlanFehl = 0;

// Letzter Sonntag im Maerz bzw. Oktober (gilt 1900-2099).
static int letzterSonntag(int jahr, bool maerz) {
  return 31 - ((maerz ? (5 * jahr / 4 + 4) : (5 * jahr / 4 + 1)) % 7);
}

// Sommerzeit in Mitteleuropa: letzter Sonntag im Maerz 01:00 UTC bis letzter
// Sonntag im Oktober 01:00 UTC.
static bool istSommerzeit(const struct tm& g) {
  const int jahr = g.tm_year + 1900, monat = g.tm_mon + 1;
  if (monat < 3 || monat > 10) return false;
  if (monat > 3 && monat < 10) return true;
  const int wechsel = letzterSonntag(jahr, monat == 3);
  if (g.tm_mday > wechsel) return monat == 3;
  if (g.tm_mday < wechsel) return monat == 10;
  return (monat == 3) ? (g.tm_hour >= 1) : (g.tm_hour < 1);
}

// Eine Zeit (UTC) uebernehmen und die lokale Stunde daraus merken.
static void zeitSetzen(unsigned long t) {
  if (t < 1700000000UL) return;          // nichts Brauchbares (vor 2023)
  zeitEpoch = t;
  zeitEpochMs = millis();
  const time_t tt = (time_t)t;
  struct tm g;
  gmtime_r(&tt, &g);
  zeitStunde = (int8_t)((g.tm_hour + (istSommerzeit(g) ? 2 : 1)) % 24);
}

// Die lokale Stunde JETZT - aus der zuletzt geholten Zeit und dem, was seither
// vergangen ist. `zeitStunde` allein ist die Stunde des Holens und blieb
// stehen: am 1.12.2026 meldete die Saeule um halb fuenf am Nachmittag
// "stunde 5, nachtruhe true", elf Stunden nach dem Start. -1 = unbekannt.
static int8_t stundeJetzt() {
  if (zeitStunde < 0 || !zeitEpoch) return -1;
  const time_t tt = (time_t)(zeitEpoch + (millis() - zeitEpochMs) / 1000UL);
  struct tm g;
  gmtime_r(&tt, &g);
  return (int8_t)((g.tm_hour + (istSommerzeit(g) ? 2 : 1)) % 24);
}

// Zeit holen und die lokale Stunde merken. Klappt es nicht, bleibt sie
// unbekannt - und unbekannt heisst still (siehe nachtruhe()).
static void zeitHolen() {
  if (WiFi.status() != WL_CONNECTED) return;
  zeitSetzen(WiFi.getTime());
}

// Sekunden seit 1970 aus einem Datum (nach Howard Hinnant). Die Standard-
// Bibliothek des R4 hat kein timegm, und mktime rechnet mit einer Zeitzone,
// die es hier nicht gibt.
static unsigned long epochAus(int jahr, int monat, int tag, int h, int m, int s) {
  jahr -= monat <= 2;
  const long era = (jahr >= 0 ? jahr : jahr - 399) / 400;
  const unsigned yoe = (unsigned)(jahr - era * 400);
  const unsigned doy = (153 * (monat + (monat > 2 ? -3 : 9)) + 2) / 5 + tag - 1;
  const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  const long tage = era * 146097L + (long)doe - 719468L;
  return (unsigned long)tage * 86400UL + (unsigned long)h * 3600UL
         + (unsigned long)m * 60UL + (unsigned long)s;
}

// Zweite Zeitquelle: der Date-Kopf jeder Antwort von Home Assistant
// ("Date: Thu, 20 Nov 2026 16:35:12 GMT"). Der Koprozessor liefert seine
// NTP-Zeit erst Sekunden nach dem Verbinden - und manchmal gar nicht. Home
// Assistant steht im eigenen Netz und antwortet immer.
static bool zeitAusDate(const String& kopf) {
  int p = kopf.indexOf("Date: ");
  if (p < 0) p = kopf.indexOf("date: ");
  if (p < 0 || kopf.length() < (unsigned)p + 31) return false;
  const String d = kopf.substring(p + 6, p + 35);
  const int tag  = d.substring(5, 7).toInt();
  const int jahr = d.substring(12, 16).toInt();
  const int h = d.substring(17, 19).toInt();
  const int m = d.substring(20, 22).toInt();
  const int s = d.substring(23, 25).toInt();
  const int mi = String("JanFebMarAprMayJunJulAugSepOctNovDec").indexOf(d.substring(8, 11));
  if (mi < 0 || mi % 3 != 0 || tag < 1 || tag > 31 || jahr < 2023) return false;
  zeitSetzen(epochAus(jahr, mi / 3 + 1, tag, h, m, s));
  return zeitStunde >= 0;
}

// Soll die Saeule still hochkommen? Im Zweifel ja: lieber einmal zu oft
// dunkel als einmal um Viertel vor fuenf hell.
static bool nachtruhe() {
#ifdef TEST_NACHTRUHE
  return true;                 // am Tisch: jeder Start ist ein stiller Start
#endif
  const int8_t h = stundeJetzt();
  if (h < 0) return true;
  return h >= RUHE_VON_UHR && h < RUHE_BIS_UHR;
}

ArduinoLEDMatrix matrix;
WiFiServer server(80);
WiFiServer sseServer(SSE_PORT);

// --------------------------------------------------------------- Leuchten

// Nummern wie im Stromlaufplan SIG-R4-E. Sie bleiben stabil, auch wenn sich
// an der Verdrahtung etwas aendert - die Entitaeten in Home Assistant haengen
// daran.
// Spalten: Nummer, Pin, Name, Rolle, Farbe. Die Pins sind seit 1.28.0 neu (siehe Kopf).
static Leuchte LEUCHTEN[] = {
  {1, 2, "Gruen",       R_STUFE, "gruen"  },
  {2, 3, "Orange",      R_STUFE, "orange" },
  {3, 4, "Rot",         R_STUFE, "rot"    },
  {4, 5, "Hinweis",     R_STUFE, "hinweis"},
  // Nummer 5 ist wieder die Blitz-Warnleuchte (bis 1.25.0 auf D2, in 1.26.0
  // die LED im Not-Halt-Taster, in 1.27.0 auskommentiert). Faellt sie wieder
  // weg: Zeile auskommentieren, IDX_WARN = KEIN_AUSGANG, IDX_TON = 4.
  {5, 7, "Warnleuchte", R_WARN,  "warn"   },
  {6, 6, "Ton",         R_TON,   "ton"    },
};
static const uint8_t ANZAHL = sizeof(LEUCHTEN) / sizeof(LEUCHTEN[0]);
static const uint8_t STUFEN = 4;        // Index 0..3 sind die Stufen der Saeule
static const uint8_t KEIN_AUSGANG = 255;
static const uint8_t IDX_WARN = 4;      // Index der Warnleuchte
static const uint8_t IDX_TON = 5;       // Index des Tongebers

static bool istAn[ANZAHL];              // was gerade wirklich gesetzt ist
static bool manuell[ANZAHL];            // Wunsch in der Betriebsart "manuell"
// Blinken in der Betriebsart "manuell": je Stufe eine Periode in ms (0 heisst
// dauerhaft an) und ein Versatz innerhalb der Periode. Der Versatz ist alles,
// was ein stehendes Bild von einer Bewegung unterscheidet - zwei Lampen mit
// halber Periode Versatz blinken im Wechsel, drei mit je einem Drittel laufen
// die Saeule hinauf oder hinunter. Getaktet wird im Geraet, im Zeitgeber alle
// 10 ms: ein Takt aus dem Netz waere ein Zufallstakt.
static const uint16_t TAKT_MAX_MS = 60000;
static uint16_t manuellTakt[STUFEN];
static uint16_t manuellVersatz[STUFEN];
static uint16_t manuellAn[STUFEN];        // 1.30.0: so lange brennt die Lampe je Periode (0 = die halbe) - fuer Lauflicht und kurze Blitze
static unsigned long manuellAb = 0;     // ab wann der manuelle Takt zaehlt

// Jedes von Hand gestellte Bild loescht den Takt: wer eine Lampe einzeln
// schaltet, will sie leuchten sehen und nicht blinken.
static void manuellTaktAus() {
  for (uint8_t s = 0; s < STUFEN; s++) manuellTakt[s] = manuellVersatz[s] = manuellAn[s] = 0;
}
static int8_t leuchteIndex(int nr) {
  for (uint8_t i = 0; i < ANZAHL; i++) if (LEUCHTEN[i].nr == nr) return (int8_t)i;
  return -1;
}

// Die LED an Ausgang 5 von Hand: an/aus (warnAn) und ein Takt in ms,
// 0 = dauerhaft. Ohne den Ausgang (auskommentiert) wirkt das auf nichts.
static const uint16_t NOTHALT_LED_TAKT_MIN_MS = 100;
static volatile uint16_t nothaltLedTakt = 0;
static unsigned long     nothaltLedAb = 0;

static void setzen(uint8_t i, bool an) {
  if (i >= ANZAHL) return;             // ein Ausgang, den es nicht gibt
  istAn[i] = an;
  digitalWrite(LEUCHTEN[i].pin, an ? HIGH : LOW);
}

// --------------------------------------------------------------- Zustaende

// Auf welcher Stufe steht die Moduslampe? (0 gruen, 1 orange, 2 rot)
// Welche Stufen gehoeren zum stehenden Bild eines Status? Als Maske, Bit 0 ist
// Stufe 1 (gruen). Frueher war das eine einzelne "Moduslampe" - der Blinker
// laesst aber alle vier stehen und der Kreuzwechsel zwei.
static uint8_t ruheMaske(Status s) {
  switch (s) {
    case ACHTUNG:  return 0b0010;            // orange
    case STOERUNG:
    case ALARM:    return 0b0100;            // rot
    case KREUZ:    return 0b1010;            // orange und Hinweis - das erste Paar
    case BLINKER:  return 0b1111;            // alle vier
    default:       return 0b0001;            // gruen
  }
}

// Welche Stufen gehoeren zum Status, auch wenn sie blinken? Das ist der
// logische Zustand, den Home Assistant sieht.
static uint8_t sollMaske(Status s) {
  switch (s) {
    case RUHE:     return 0b0001;
    case HINWEIS:  return 0b1001;
    case ACHTUNG:  return 0b1010;
    case STOERUNG:
    case ALARM:    return 0b1100;
    case KREUZ:
    case BLINKER:  return 0b1111;
    default:       return 0b0001;
  }
}

static const unsigned long AUFBAU_MS = 180;    // je Stufe beim Hochlaufen
static const unsigned long ABBAU_MS  = 180;    // je Stufe beim Abraeumen
static const unsigned long RUHE_MS   = 1400;   // Moduslampe steht still

static Status status = RUHE;
static bool autoModus = true;
static bool warnAn = false;
// Der Alarm nimmt die Warnleuchte mit - aber erst, wenn das Alarmbild wirklich
// laeuft, nicht schon waehrend der Ansage. Beim Verlassen des Alarms bekommt
// sie wieder den Stand, den sie vorher von Hand hatte.
static bool warnVomAlarm = false;
static bool warnVorAlarm = false;
// Der Tongeber: piept, solange Strom drauf ist. Bewusst nicht im Flash
// gemerkt - nach einem Stromausfall ist er aus.
static bool tonAn = false;
// Der Tongeber im Takt (1.25.0, Max am 1.12.2026: "alle vier plus den Ton
// Blinktakt einzeln"). Periode in ms, halb an, halb aus; 0 heisst Dauerton.
// Getaktet wird im Zeitgeber wie bei den Stufen. Er haengt an einem Relais,
// darum nicht schneller als TON_TAKT_MIN_MS. Wie der Ton selbst wird der Takt
// nicht gemerkt: "Alles aus", der stille Start und jedes Ausschalten loeschen ihn.
static const uint16_t TON_TAKT_MIN_MS = 200;
static volatile uint16_t tonTakt = 0;
static unsigned long tonAb = 0;         // ab wann der Takt zaehlt
static bool tonImTakt() {
  if (!tonTakt) return true;
  return ((millis() - tonAb) % tonTakt) < (tonTakt / 2u);
}
// Kurzer Hinweiston: der Tongeber piept ein paar Mal ganz kurz und ist danach
// wieder aus - ein Quittungston, kein Alarm. Die Folge laeuft im Zeitgeber ab
// (alle 10 ms), nicht in der Schleife: die steht beim Ausliefern einer Seite
// auch mal eine Sekunde, und dann waere aus dem kurzen Piep ein Ton geworden.
// Die Folge steht als Liste von Halbschritten da (Dauer, Ton an oder aus),
// nicht als Anzahl: so laesst sich ein Rhythmus geben, nicht nur ein
// gleichmaessiges Klopfen. Max wollte "erst einer, Pause, dann zwei" - das
// sind die Gruppen {1, 2} (17.11.2026). Kurze Toene waren am Geraet nicht zu
// hoeren: das Relais zieht erst an, und der Tongenerator braucht einen
// Augenblick, bis er Luft bewegt.
static const uint8_t  PIEP_SCHRITTE_MAX = 16;
static const uint16_t PIEP_SCHRITT_MAX_MS = 3000;   // kein Dauerton aus Versehen
// Das Standardmuster: Dauern in ms, abwechselnd Ton und Pause, die erste Zahl
// ist ein Ton. Am Ende steht kein Nachklang.
static const uint16_t PIEP_MUSTER[] = {400, 500, 800};

static volatile uint16_t piepDauer[PIEP_SCHRITTE_MAX];
static volatile uint8_t  piepTon[PIEP_SCHRITTE_MAX];   // 1 Ton, 0 Pause
static volatile uint8_t  piepSchritte = 0;     // so viele sind gefuellt
static volatile uint8_t  piepIndex    = 0;     // welcher gerade laeuft
static volatile bool     piepAn       = false; // Ton im laufenden Schritt
static volatile uint32_t piepBis      = 0;     // bis wann er gilt (millis)
static bool testAn = false;

static unsigned long statusSeit = 0;
static bool wechselAktiv = false;
static bool pfeilHoch = true;
static unsigned long blinkAb = 0;   // ab wann der Blinktakt zaehlt
// Steht ohnehin schon die ganze Saeule (aus dem Blinker heraus), waere ein
// Aufbau nur ein Stolperer: dann alle kurz halten und gleich abraeumen.
static bool mitAufbau = true;
static const unsigned long HALT_MS = 300;

static uint8_t abbauFolge[STUFEN];
static uint8_t abbauSchritte = 0;

// Abgeraeumt wird immer von oben nach unten, und nur was nicht zum Bild des
// neuen Status gehoert. Beim Blinker bleibt dadurch alles stehen und es gibt
// gar keinen Abbau.
static void abbauFolgeBauen(uint8_t maske) {
  abbauSchritte = 0;
  for (int s = STUFEN - 1; s >= 0; s--)
    if (!(maske & (1 << s))) abbauFolge[abbauSchritte++] = (uint8_t)s;
}

static unsigned long wechselZeit()  { return millis() - statusSeit; }
static unsigned long aufbauDauer()  { return mitAufbau ? STUFEN * AUFBAU_MS : HALT_MS; }
static unsigned long wechselDauer() { return aufbauDauer() + abbauSchritte * ABBAU_MS; }
// Alle drei Phasen haengen allein an der Zeit. Frueher endete die Ruhephase
// erst, wenn die Schleife "wechselAktiv" loeschte - und die kann beim
// Ausliefern einer Seite ueber eine Sekunde stehen. Die Moduslampe stand dann
// zu lange still, bevor das Blinken anfing.
static bool imWechsel()   { return wechselAktiv && wechselZeit() < wechselDauer(); }
static bool imAufbau()    { return wechselZeit() < aufbauDauer(); }
static bool inRuhephase() {
  return wechselAktiv && wechselZeit() >= wechselDauer()
                      && wechselZeit() < wechselDauer() + RUHE_MS;
}
static bool eingerastet() { return !wechselAktiv || wechselZeit() >= wechselDauer() + RUHE_MS; }

static void sseSenden();   // vorab
static bool adresseDa();   // vorab
static void wdFrisch();    // vorab

static void statusSetzen(Status neu, bool ansage = true, bool erzwingen = false) {
  if (neu == status && ansage && !erzwingen) return;
  // Geschlossen aendern: die Unterbrechung stellt zwischendurch die Lampen
  // und darf keinen halb umgestellten Zustand zu sehen bekommen.
  noInterrupts();
  pfeilHoch = (neu >= status);
  mitAufbau = (ruheMaske(status) != 0b1111);   // kam die Saeule komplett an?
  abbauFolgeBauen(ruheMaske(neu));
  status = neu;
  statusSeit = millis();
  wechselAktiv = ansage;
  // Der Blinktakt zaehlt ab dem Einrasten, nicht ab dem Einschalten des
  // Geraets. Sonst ist der erste Impuls angeschnitten, und beim Alarm faellt
  // Rot im Einrastmoment aus, statt aus der Ruhephase weiterzuleuchten.
  blinkAb = statusSeit + (ansage ? aufbauDauer() + abbauSchritte * ABBAU_MS + RUHE_MS : 0);
  interrupts();
}

// Taktgeber des Blinkens: true in der ersten Haelfte jeder Periode, gezaehlt
// ab dem Einrasten des Status.
static bool takt(unsigned long periode) {
  return ((millis() - blinkAb) % periode) < (periode / 2);
}

// Derselbe Gedanke fuer die Betriebsart "manuell", mit eigenem Nullpunkt und
// einem Versatz je Lampe. Periode 0 heisst dauerhaft an.
static bool taktManuell(uint16_t periode, uint16_t versatz, uint16_t an) {
  if (!periode) return true;
  return ((millis() - manuellAb + versatz) % periode) < (an ? an : periode / 2u);
}

// ------------------------------------------------------------- Testmodus

// Lauflicht ueber die vier Stufen, die Warnleuchte blitzt in Schueben -
// so sieht man jede Leuchte einmal, ohne die Blitzroehre zu quaelen.
static const unsigned long TEST_SCHRITT_MS = 300;
static const unsigned long TEST_WARN_AN_MS = 2000;
static const unsigned long TEST_WARN_AUS_MS = 3000;
static unsigned long testSeit = 0;       // ab wann der Testmodus laeuft

static void testStellen() {
  // Ab dem Einschalten zaehlen, sonst ist der erste Schritt angeschnitten
  unsigned long t = millis() - testSeit;
  uint8_t i = (uint8_t)((t / TEST_SCHRITT_MS) % (STUFEN * 2 - 2));   // hin und zurueck
  if (i >= STUFEN) i = (uint8_t)(STUFEN * 2 - 2 - i);
  for (uint8_t s = 0; s < STUFEN; s++) setzen(s, s == i);
  unsigned long p = t % (TEST_WARN_AN_MS + TEST_WARN_AUS_MS);
  setzen(IDX_WARN, p < TEST_WARN_AN_MS);
  setzen(IDX_TON, false);     // der Testmodus laeuft lautlos
}

// --------------------------------------------------------- Selbstdiagnose

static const uint8_t DIAG_PUNKTE = 4 + ANZAHL;    // WLAN, USB, Rueckmeldung, Speicher
static DiagPunkt diag[DIAG_PUNKTE];
static uint8_t diagAnzahl = 0;
static int8_t diagSchritt = -1;          // -1 = laeuft nicht
static unsigned long diagSeit = 0;
static bool diagFertig = false;
static bool diagRueckmeldung = false;    // liest der Pin seinen Pegel zurueck?
static unsigned long diagEnde = 0;

static void diagEintrag(const char* name, int8_t ok, const char* text) {
  if (diagAnzahl >= DIAG_PUNKTE) return;
  diag[diagAnzahl].name = name;
  diag[diagAnzahl].ok = ok;
  strncpy(diag[diagAnzahl].text, text, sizeof(diag[0].text) - 1);
  diag[diagAnzahl].text[sizeof(diag[0].text) - 1] = 0;
  diagAnzahl++;
}

extern "C" char* sbrk(int incr);
static int freierRam() {
  char oben;
  return &oben - reinterpret_cast<char*>(sbrk(0));
}

// USB-Erkennung gibt es hier bewusst nicht. Am 14.11. gemessen: INTSTS0 des
// RA4M1 liest aus dem Sketch durchweg 0 (VBSTS und DVSQ also auch), und das
// gilt auch, nachdem man VDCEN selbst setzt - der Core laesst die
// VBUS-Erkennung aus, aber das allein ist es nicht. tud_cdc_connected() hinter
// (bool)Serial bleibt umgekehrt dauerhaft true, auch ohne offenen Port. Damit
// laesst sich weder "Spannung da" noch "Rechner dran" ehrlich anzeigen.

// Zustand vor der Diagnose, um ihn danach wiederherzustellen
static bool diagVorherAuto = true;
static Status diagVorherStatus = RUHE;
static bool diagVorherWarn = false;

static void diagnoseStarten() {
  diagVorherAuto = autoModus;
  diagVorherStatus = status;
  diagVorherWarn = warnAn;
  diagAnzahl = 0;
  diagSchritt = 0;
  diagFertig = false;
  diagSeit = millis();
}

static void diagnoseSchritt() {
  char zeile[52];
  unsigned long seit = millis() - diagSeit;

  // 0 WLAN, 1 USB, 2 Rueckmeldung: sofort. Danach je Leuchte 400 ms.
  if (diagSchritt == 0) {
    long r = WiFi.RSSI();
    snprintf(zeile, sizeof(zeile), "%s, %ld dBm, %s",
             WiFi.SSID(), r, WiFi.localIP().toString().c_str());
    diagEintrag("WLAN", WiFi.status() == WL_CONNECTED ? 1 : 0, zeile);
    diagSchritt = 1;
    return;
  }
  if (diagSchritt == 1) {
    snprintf(zeile, sizeof(zeile), "%s, Firmware %s", HOSTNAME, VERSION);
    diagEintrag("Geraet", 1, zeile);
    diagSchritt = 2;
    return;
  }
  if (diagSchritt == 2) {
    // Pruefen, ob digitalRead einem Ausgang ueberhaupt folgt
    uint8_t pin = LEUCHTEN[0].pin;
    digitalWrite(pin, HIGH);
    delayMicroseconds(50);
    int hoch = digitalRead(pin);
    digitalWrite(pin, LOW);
    delayMicroseconds(50);
    int tief = digitalRead(pin);
    setzen(0, false);
    diagRueckmeldung = (hoch == HIGH && tief == LOW);
    diagEintrag("Pinrueckmeldung", diagRueckmeldung ? 1 : -1,
                diagRueckmeldung ? "Ausgaenge lesen ihren Pegel zurueck"
                                 : "nicht lesbar - Leuchten nur gesetzt");
    diagSchritt = 3;
    diagSeit = millis();
    return;
  }
  if (diagSchritt >= 3 && diagSchritt < (int8_t)(3 + ANZAHL)) {
    uint8_t i = (uint8_t)(diagSchritt - 3);
    if (seit == 0 || !istAn[i]) {
      for (uint8_t k = 0; k < ANZAHL; k++) setzen(k, k == i);
    }
    if (seit < 400) return;
    int pegel = digitalRead(LEUCHTEN[i].pin);
    bool ok = !diagRueckmeldung || pegel == HIGH;
    if (diagRueckmeldung)
      snprintf(zeile, sizeof(zeile), "Pin D%u liest %d", LEUCHTEN[i].pin, pegel);
    else
      snprintf(zeile, sizeof(zeile), "Pin D%u gesetzt", LEUCHTEN[i].pin);
    diagEintrag(LEUCHTEN[i].name, ok ? 1 : 0, zeile);
    setzen(i, false);
    diagSchritt++;
    diagSeit = millis();
    return;
  }
  // Letzter Punkt: Speicher und Laufzeit
  snprintf(zeile, sizeof(zeile), "%d Byte RAM frei, %lu s Laufzeit",
           freierRam(), millis() / 1000);
  diagEintrag("Speicher", freierRam() > 2000 ? 1 : 0, zeile);

  diagSchritt = -1;
  diagFertig = true;
  diagEnde = millis();
  autoModus = diagVorherAuto;
  warnAn = diagVorherWarn;
  warnVomAlarm = false;       // der Alarm darf sie gleich wieder uebernehmen
  statusSetzen(diagVorherStatus, false);
  sseSenden();
}

static bool diagLaeuft() { return diagSchritt >= 0; }

static bool diagAllesOk() {
  for (uint8_t i = 0; i < diagAnzahl; i++) if (diag[i].ok == 0) return false;
  return diagAnzahl > 0;
}

// ------------------------------------------------------------- Leuchtbild

// Alarm und Warnleuchte zusammenbringen. Eingerastet heisst: die Ansage ist
// durch und die Ruhephase auch - genau der Augenblick, in dem Rot und
// Hinweisleuchte im Wechsel zu blinken anfangen.
// Ein Muster anstossen: "dauern" sind Millisekunden, abwechselnd Ton und
// Pause, die erste Zahl ist ein Ton. Damit ist jeder Rhythmus beschreibbar -
// {400, 500, 800} heisst kurz, Pause, lang. Laeuft gerade schon eine Folge,
// wird sie ersetzt: zweimal hintereinander auf "Ampel" zu druecken soll nicht
// zwei Folgen uebereinanderlegen. Eine Pause am Ende wird weggelassen, die
// hoert ohnehin niemand.
static void piepMuster(const uint16_t* dauern, uint8_t anzahl) {
  if (!dauern || anzahl == 0) return;
  if (anzahl > PIEP_SCHRITTE_MAX) anzahl = PIEP_SCHRITTE_MAX;
  if ((anzahl % 2) == 0) anzahl--;          // letzte Pause faellt weg
  if (anzahl == 0) return;

  noInterrupts();
  for (uint8_t i = 0; i < anzahl; i++) {
    uint16_t d = dauern[i];
    if (d > PIEP_SCHRITT_MAX_MS) d = PIEP_SCHRITT_MAX_MS;
    piepDauer[i] = d;
    piepTon[i]   = (uint8_t)((i % 2) == 0);   // gerade Stellen sind Toene
  }
  piepSchritte = anzahl;
  piepIndex    = 0;
  piepAn       = true;                        // der erste Schritt ist ein Ton
  piepBis      = millis() + piepDauer[0];
  interrupts();
}

// Den laufenden Schritt weiterzaehlen. Wird im Zeitgeber gerufen.
static void piepPflegen() {
  if (piepIndex >= piepSchritte) {
    piepAn = false;
    return;
  }
  if ((int32_t)(millis() - piepBis) < 0) return;
  piepIndex++;
  if (piepIndex >= piepSchritte) {
    piepAn = false;
    piepSchritte = 0;
    return;
  }
  piepAn  = (piepTon[piepIndex] != 0);
  piepBis = millis() + piepDauer[piepIndex];
}

static void alarmWarnPflegen() {
  // Nur eine echte Warnleuchte haengt am Alarm; ohne Ausgang 5 gar nichts.
  if (IDX_WARN >= ANZAHL || LEUCHTEN[IDX_WARN].rolle != R_WARN) return;
  bool soll = autoModus && !testAn && status == ALARM && eingerastet();
  if (soll && !warnVomAlarm) {
    warnVorAlarm = warnAn;
    warnAn = true;
    warnVomAlarm = true;
  } else if (!soll && warnVomAlarm) {
    warnAn = warnVorAlarm;
    warnVomAlarm = false;
  }
}

static void lampenStellen() {
  if (diagLaeuft()) return;            // die Diagnose stellt selbst
  if (testAn) { testStellen(); return; }

  // Warnleuchte und Tongeber: eigene Schalter, unabhaengig von der
  // Betriebsart - darum vor allen Rueckkehrpunkten dieser Funktion
  setzen(IDX_WARN, warnAn && (!nothaltLedTakt
                               || ((millis() - nothaltLedAb) % nothaltLedTakt) < (nothaltLedTakt / 2u)));
  // Der Dauerton des Schalters und der kurze Hinweiston teilen sich den
  // Ausgang. Nur der Schalter steht im JSON - ein Piep ist kein Zustand.
  setzen(IDX_TON, (tonAn && tonImTakt()) || piepAn);

  if (!autoModus) {
    for (uint8_t s = 0; s < STUFEN; s++)
      setzen(s, manuell[s] && taktManuell(manuellTakt[s], manuellVersatz[s], manuellAn[s]));
    return;
  }

  uint8_t maske = ruheMaske(status);

  if (imWechsel()) {
    if (imAufbau()) {
      if (!mitAufbau) {
        for (uint8_t s = 0; s < STUFEN; s++) setzen(s, true);   // alle halten
      } else {
        uint8_t i = (uint8_t)(wechselZeit() / AUFBAU_MS);
        for (uint8_t s = 0; s < STUFEN; s++)
          setzen(s, pfeilHoch ? (s <= i) : (s >= STUFEN - 1 - i));
      }
    } else {
      uint8_t j = (uint8_t)((wechselZeit() - aufbauDauer()) / ABBAU_MS);
      if (abbauSchritte && j >= abbauSchritte) j = abbauSchritte - 1;
      uint8_t aus = 0;
      for (uint8_t k = 0; k <= j && k < abbauSchritte; k++) aus |= (uint8_t)(1 << abbauFolge[k]);
      for (uint8_t s = 0; s < STUFEN; s++)
        setzen(s, (maske & (1 << s)) || !(aus & (1 << s)));
    }
    return;
  }

  if (inRuhephase()) {
    for (uint8_t s = 0; s < STUFEN; s++) setzen(s, (maske >> s) & 1);
    return;
  }

  switch (status) {
    case RUHE:
      setzen(0, true);  setzen(1, false); setzen(2, false); setzen(3, false);
      break;
    case HINWEIS:
      setzen(0, true);  setzen(1, false); setzen(2, false); setzen(3, takt(2000));
      break;
    case ACHTUNG:
      setzen(0, false); setzen(1, true);  setzen(2, false); setzen(3, takt(800));
      break;
    case STOERUNG:
      setzen(0, false); setzen(1, false); setzen(2, true);  setzen(3, takt(400));
      break;
    case ALARM:
      setzen(0, false); setzen(1, false); setzen(2, takt(500)); setzen(3, !takt(500));
      break;

    case KREUZ: {
      // Zwei Paare ueber Kreuz: oben orange mit Stufe 2, dann gruen mit rot.
      // Nie beide Paare zugleich, nie alles dunkel. Ohne Warnleuchte.
      bool paarOben = takt(600);
      setzen(0, !paarOben);   // gruen
      setzen(1, paarOben);    // orange
      setzen(2, !paarOben);   // rot
      setzen(3, paarOben);    // Hinweis, oben
      break;
    }

    case BLINKER: {
      // Alle vier zusammen, schnell
      bool an = takt(300);
      for (uint8_t s = 0; s < STUFEN; s++) setzen(s, an);
      break;
    }

    default: break;
  }
}

// -------------------------------------------------------------- LED-Matrix

// Die Matrix zeigt die Saeule im Kleinen: vier Balken von unten nach oben,
// genau die, die gerade brennen. Blinkt die Hinweisleuchte, blinkt der oberste
// Balken mit; die Blitz-Warnleuchte legt zwei Striche an die Seiten.
// Buchstaben auf zwoelf mal acht Punkten waren nicht zu entziffern, ein
// Abbild der Saeule schon - und es sagt mehr.

static void matrixZahl(const char* text) {
  matrix.beginDraw();
  matrix.clear();
  matrix.stroke(0xFFFFFFFF);
  matrix.textFont(Font_5x7);
  matrix.beginText(text[1] ? 1 : 4, 1, 0xFFFFFF);
  matrix.println(text);
  matrix.endText();
  matrix.endDraw();
}

// Letztes Glied der Adresse, Ziffer fuer Ziffer - drei Stellen passen nicht
// nebeneinander auf zwoelf Punkte, nacheinander sind sie gut lesbar.
static void matrixAdresse(uint8_t letztes) {
  char ziffern[4];
  snprintf(ziffern, sizeof(ziffern), "%u", (unsigned)letztes);
  for (uint8_t runde = 0; runde < 2; runde++) {
    for (char* z = ziffern; *z; z++) {
      char eine[2] = {*z, 0};
      matrixZahl(eine);
      delay(600);
    }
    matrix.beginDraw(); matrix.clear(); matrix.endDraw();
    delay(250);
  }
}

static uint8_t matrixBild = 0xFF;      // Signatur des zuletzt gezeichneten Bildes

static bool ohneNetz();     // vorab

static void matrixSpiegeln() {
  uint8_t sig = 0;
  for (uint8_t i = 0; i < ANZAHL; i++) if (istAn[i]) sig |= (uint8_t)(1 << i);
  if (ohneNetz()) sig ^= 0x80;        // der Punkt gehoert zur Signatur
  if (sig == matrixBild) return;       // nur zeichnen, wenn sich etwas aendert
  matrixBild = sig;

  static const uint8_t ZEILE[STUFEN] = {7, 5, 3, 1};   // Stufe 1 unten
  matrix.beginDraw();
  matrix.clear();
  matrix.noStroke();
  matrix.fill(0xFFFFFF);
  for (uint8_t s = 0; s < STUFEN; s++)
    if (istAn[s]) matrix.rect(3, ZEILE[s], 6, 1);
  if (IDX_WARN < ANZAHL && istAn[IDX_WARN]) {
    matrix.rect(0, 0, 1, 8);
    matrix.rect(11, 0, 1, 8);
  }
  if (istAn[IDX_TON]) matrix.rect(5, 0, 2, 1);
  // Kein Netz: ein Punkt unten links. Damit sieht man am Geraet, dass es
  // laeuft und nur das WLAN fehlt - vorher war die Matrix dabei leer, und
  // eine leere Matrix ist von "kein Strom" nicht zu unterscheiden.
  if (ohneNetz()) matrix.rect(0, 7, 1, 1);
  matrix.endDraw();
}

// Ein Takt fuer die Schleife: nur noch die Matrix. Lampen und Alarmkopplung
// macht der Zeitgeber unten.
static void takten() {
  matrixSpiegeln();
}

// --------------------------------------------------------- Taktgeber (GPT)
//
// Das Blinken darf nicht davon abhaengen, was das Netz gerade tut. Beim
// UNO R4 WiFi laeuft jede Socket-Operation ueber eine Uebertragung an den
// ESP32-S3, der das WLAN macht - eine einzelne Anfrage haelt die Schleife
// dadurch leicht 200 ms auf, und genau so sah das Blinken auch aus.
// Darum stellt ein Hardware-Zeitgeber die Ausgaenge hundert Mal je Sekunde,
// voellig unabhaengig von loop(). In der Unterbrechung wird nur geschaltet:
// keine Strings, keine Matrix, kein Netz.

// ---------------------------------------------------------- Mitschreiber
//
// Zum Pruefen der Animationen: bei jeder Aenderung des Leuchtbildes schreibt
// der Takt einen Eintrag mit Zeitstempel mit. Nur so laesst sich von aussen
// nachmessen, ob eine Stufe wirklich 180 ms steht und die Stoerung wirklich
// mit 200 ms blinkt - eine HTTP-Abfrage ist dafuer viel zu langsam.

struct Spur { uint32_t t; uint8_t muster; };
static const uint16_t SPUR_MAX = 140;
static Spur spur[SPUR_MAX];
static volatile uint16_t spurAnzahl = 0;
static volatile bool spurLaeuft = true;   // ab dem Einschalten, fuer den Startablauf

static void spurSchreiben() {
  if (!spurLaeuft) return;
  uint8_t m = 0;
  for (uint8_t i = 0; i < ANZAHL; i++) if (istAn[i]) m |= (uint8_t)(1 << i);
  if (spurAnzahl && spur[spurAnzahl - 1].muster == m) return;
  if (spurAnzahl >= SPUR_MAX) { spurLaeuft = false; return; }
  spur[spurAnzahl].t = millis();
  spur[spurAnzahl].muster = m;
  spurAnzahl++;
}

FspTimer taktgeber;

// Abstand zweier Takte: soll 10 000 us sein. Der groesste Abstand seit der
// letzten Abfrage sagt, ob das Licht wirklich unabhaengig vom Netz laeuft.
static volatile uint32_t taktLetzter = 0;
static volatile uint32_t taktMaxUs = 0;
static volatile uint32_t taktZaehler = 0;

static void taktISR(timer_callback_args_t*) {
  // Haengt die Hauptschleife? Dann das Geraet neu starten - ein dunkles,
  // stummes Geraet im Netz ist das Schlimmste, was eine Signalsaeule sein
  // kann (der Grund steht nach dem Neustart in "start_grund": "Software").
  if (wdScharf && (uint32_t)(millis() - schleifeBegann) > WD_FRIST_MS) {
    wdScharf = false;
    NVIC_SystemReset();
  }
  uint32_t jetzt = micros();
  if (taktLetzter) {
    uint32_t ab = jetzt - taktLetzter;
    if (ab > taktMaxUs) taktMaxUs = ab;
  }
  taktLetzter = jetzt;
  taktZaehler++;

  spurSchreiben();                     // auch Startablauf und Diagnose mitschreiben
  if (phase != PH_BETRIEB) return;     // den Startablauf stellt die Schleife
  if (diagLaeuft()) return;            // die Diagnose auch
  piepPflegen();
  alarmWarnPflegen();
  lampenStellen();
}

static bool taktgeberStarten() {
  uint8_t typ;
  int8_t kanal = FspTimer::get_available_timer(typ);
  if (kanal < 0) {
    FspTimer::force_use_of_pwm_reserved_timer();
    kanal = FspTimer::get_available_timer(typ, true);
  }
  if (kanal < 0) return false;
  if (!taktgeber.begin(TIMER_MODE_PERIODIC, typ, (uint8_t)kanal, 100.0f, 0.0f, taktISR, nullptr))
    return false;
  if (!taktgeber.setup_overflow_irq()) return false;
  if (!taktgeber.open()) return false;
  return taktgeber.start();
}

// ------------------------------------------------------- Gedaechtnis (Flash)
//
// Es gibt keins mehr. Bis 1.1.0 lagen Status, Betriebsart und Warnleuchte im
// Daten-Flash, damit die Saeule nach einem Stromausfall wieder so dastand wie
// vorher. Seit dem stillen Start (1.2.0) nimmt sie beim Einschalten gar
// nichts auf - die Steckdose geht um Viertel vor fuenf an, und bis der Vorlauf
// kommt, darf nichts leuchten. Damit war das Merken nicht nur nutzlos, es
// hat den Daten-Flash umsonst beschrieben.

// ------------------------------------------------------------ Startablauf
//
// Sobald Strom da ist, laeuft die Saeule einmal sichtbar durch: von unten
// nach oben dazu, alle zusammen mit einem Blitz, dann von oben nach unten
// wieder aus. Danach zeigt die Matrix Version und Adresse, und die Saeule
// nimmt den Status wieder auf, der vor dem Stromausfall stand.

static unsigned long startSeit = 0;

// Ein Punkt laeuft einmal hoch und wieder runter, dann blitzt die Saeule
// zweimal komplett auf - kurz, lebendig, und man sieht jede Leuchte einzeln
// und alle zusammen. Danach ist alles dunkel und der alte Status kommt.
static const unsigned long ST_LAUF_MS = 120;              // je Stufe beim Lauflicht
static const unsigned long ST_LAUF_ENDE = 8 * ST_LAUF_MS; //  960: hoch und runter
static const unsigned long ST_BLITZ1_ENDE = ST_LAUF_ENDE + 300;   // 1260 alle an
static const unsigned long ST_PAUSE_ENDE  = ST_BLITZ1_ENDE + 200; // 1460 alles aus
static const unsigned long ST_BLITZ2_ENDE = ST_PAUSE_ENDE + 300;  // 1760 alle an
static const unsigned long ST_ENDE        = ST_BLITZ2_ENDE + 240; // 2000 aus, fertig
static const bool START_MIT_BLITZ = true;     // die Warnleuchte zuckt einmal mit
// Still starten: die Saeule steht in einem Schlafzimmer an einer Steckdose,
// die um Viertel vor fuenf angeht. Auf true gestellt laeuft stattdessen das
// Lauflicht mit den zwei Blitzen - gut zum Vorfuehren, nichts fuer die Nacht.


static void startStellen() {
  unsigned long t = millis() - startSeit;
  bool warn = false;

  if (t < ST_LAUF_ENDE) {
    // Lauflicht: 0,1,2,3,3,2,1,0 - oben und unten je zwei Schritte, damit die
    // Umkehr nicht wie ein Stolpern aussieht
    uint8_t i = (uint8_t)(t / ST_LAUF_MS);
    static const uint8_t WEG[8] = {0, 1, 2, 3, 3, 2, 1, 0};
    uint8_t an = WEG[i];
    for (uint8_t s = 0; s < STUFEN; s++) setzen(s, s == an);
  } else if (t < ST_BLITZ1_ENDE) {
    for (uint8_t s = 0; s < STUFEN; s++) setzen(s, true);
    warn = START_MIT_BLITZ;
  } else if (t < ST_PAUSE_ENDE) {
    for (uint8_t s = 0; s < STUFEN; s++) setzen(s, false);
  } else if (t < ST_BLITZ2_ENDE) {
    for (uint8_t s = 0; s < STUFEN; s++) setzen(s, true);
  } else {
    for (uint8_t s = 0; s < STUFEN; s++) setzen(s, false);
  }
  setzen(IDX_WARN, warn);
  setzen(IDX_TON, false);        // der Startablauf bleibt lautlos

  // Balken auf der Matrix waechst mit dem Ablauf
  static unsigned long letzterBalken = 0;
  if (millis() - letzterBalken > 100) {
    letzterBalken = millis();
    int breite = (int)((t * 12) / ST_ENDE);
    if (breite > 12) breite = 12;
    matrix.beginDraw();
    matrix.clear();
    matrix.noStroke();
    matrix.fill(0xFFFFFF);
    if (breite > 0) matrix.rect(0, 3, breite, 2);
    matrix.endDraw();
  }
}

// ------------------------------------------------------------------- WLAN

// ------------------------------------------------- Anmeldung bei Home Assistant

// Die Saeule traegt sich selbst in Home Assistant ein: die Integration
// "HA Wecker" bekommt ueber ihre Einrichtungs-Schnittstelle - dieselbe, die
// die Oberflaeche benutzt - ein Geraet "Signalsaeule" mit unserer Adresse.
// Laeuft nach jedem Start und danach einmal am Tag; ein zweiter Anlauf legt
// kein zweites Geraet an, sondern zieht nur die Adresse nach.
//
// Grund: Die Adresse kommt vom Router und hat schon zweimal gewechselt. Stand
// in Home Assistant die alte, war die Saeule dort nicht erreichbar - und das
// faellt erst auf, wenn der Weckruf ohne sie laeuft. Der Garagen-ESP macht es
// seit ls-1.8 genauso.
//
// Angesprochen wird Home Assistant lokal ueber HTTP (HA_HOST/HA_PORT in
// arduino_secrets.h), nicht ueber die oeffentliche Adresse: HTTPS kann dieser
// Sketch nicht, und es muss auch nicht ueber das Internet gehen.
static const unsigned long ANMELDUNG_TAG_MS    = 86400000UL;  // einmal taeglich
// Nach einem Fehlschlag bald wieder versuchen: der erste Versuch faellt oft
// auf den Augenblick, in dem das WLAN gerade erst steht oder Home Assistant
// neu startet. Eine Stunde zu warten hiesse, den ganzen Tag nicht angemeldet
// zu sein.
static const unsigned long ANMELDUNG_PAUSE_MS  = 120000UL;    // zwei Minuten
static unsigned long anmeldungZuletzt = 0;     // 0 = noch nie versucht
// Kurz nach dem Verbinden gehen ausgehende Verbindungen noch ins Leere: der
// Koprozessor hat die Adresse, aber der Netzstack ist noch nicht fertig. Die
// Anmeldung lief dann auf "Antwort 0" und schrieb einen Fehler ueber einen
// vorher guten Stand (am 21.11.2026 beim Stille-Wachhund gesehen). Darum
// eine kurze Schonzeit nach jedem Verbinden.
static const unsigned long ANMELDUNG_SCHONZEIT_MS = 15000;
static unsigned long anmeldungFruehestens = 0;
// Und noch eine Weile danach ist ein "kein Kontakt" kein Befund, sondern nur
// zu frueh: dann wird still neu versucht, statt einen guten Stand mit einem
// Fehler zu ueberschreiben.
static const unsigned long ANMELDUNG_NACHSICHT_MS = 90000;
static unsigned long verbundenSeit = 0;

// Ist ein Fehlschlag jetzt noch der jungen Verbindung zuzuschreiben?
static bool anmeldungZuFrueh() {
  return verbundenSeit && millis() - verbundenSeit < ANMELDUNG_NACHSICHT_MS;
}
static unsigned long anmeldungPause   = 0;
static bool anmeldungOk = false;
static String anmeldungText = "noch nicht versucht";
static String anmeldungRoh;     // letzte Antwort, zum Nachsehen bei Fehlern
static int anmeldungSchritt = 0;
static bool anmeldungLaeuft = false;   // gegen Rekursion, siehe warten()

// Ein POST an Home Assistant. Gibt den HTTP-Code zurueck (0 = kein Kontakt)
// und legt den Rumpf in "antwort" ab. Blockiert die Schleife ein paar
// hundert Millisekunden - das ist in Ordnung, die Lampen stellt der Zeitgeber.
// Eine Anfrage auf einer offenen Verbindung. Der Einrichtungsablauf besteht
// aus drei Schritten, und die laufen alle ueber dieselbe Verbindung: drei
// einzelne Verbindungen hintereinander scheiterten reproduzierbar beim
// dritten Mal (Code 0), weil das WLAN-Modul des R4 den Socket nicht schnell
// genug freigibt - laengere Pausen halfen nicht. Mit keep-alive gibt es das
// Problem nicht, und Home Assistant kann es.
// Warten, ohne taub zu werden. Waehrend der Anmeldung fragt Home Assistant
// die Saeule ab - der Einrichtungsablauf prueft, ob unter der gemeldeten
// Adresse wirklich eine Signalsaeule antwortet. Wer hier nur delay() macht,
// laesst genau diese Anfrage auflaufen und bekommt das Formular mit einem
// Fehler zurueck. Also wird die Wartezeit mit httpBedienen() gefuellt.
static void httpBedienen();   // vorab
static void warten(unsigned long ms) {
  const unsigned long bis = millis() + ms;
  while (millis() < bis) {
    if (WiFi.status() == WL_CONNECTED) httpBedienen();
    delay(1);
    wdFrisch();            // geplantes Warten ist kein Haenger
  }
}

static int haSchritt(WiFiClient& c, const String& pfad, const String& body, String& antwort) {
  antwort = "";
  if (!c.connected()) return 0;
  c.print("POST " + pfad + " HTTP/1.1\r\n");
  c.print("Host: " HA_HOST "\r\n");
  c.print("Authorization: Bearer " HA_TOKEN "\r\n");
  c.print("Content-Type: application/json\r\n");
  c.print("Connection: keep-alive\r\n");
  c.print("Content-Length: " + String(body.length()) + "\r\n\r\n");
  c.print(body);

  // Kopf bis zur Leerzeile, dann genau Content-Length Bytes. Zeichenweise,
  // weil connected() beim R4 schon "zu" meldet, waehrend noch Daten kommen.
  String kopf;
  kopf.reserve(400);
  const unsigned long bis = millis() + 9000;
  while (millis() < bis && kopf.indexOf("\r\n\r\n") < 0 && kopf.length() < 900) {
    if (c.available()) kopf += (char)c.read();
    else warten(2);
  }
  int code = 0;
  const int leer = kopf.indexOf(' ');
  if (leer > 0) code = kopf.substring(leer + 1, leer + 4).toInt();

  // Jede Antwort von Home Assistant traegt die Uhrzeit im Kopf - die beste
  // Gelegenheit, sie zu bekommen, wenn der Koprozessor keine liefert.
  if (zeitStunde < 0) zeitAusDate(kopf);

  long laenge = -1;
  int cl = kopf.indexOf("Content-Length:");
  if (cl < 0) cl = kopf.indexOf("content-length:");
  if (cl >= 0) laenge = kopf.substring(cl + 15, kopf.indexOf('\n', cl)).toInt();

  if (laenge > 0) {
    antwort.reserve(laenge < 1200 ? laenge + 1 : 1200);
    while (millis() < bis && (long)antwort.length() < laenge && antwort.length() < 1200) {
      if (c.available()) antwort += (char)c.read();
      else warten(2);
    }
  } else {
    // Keine Laengenangabe (chunked): einsammeln, bis eine Weile nichts kommt
    unsigned long letzte = millis();
    while (millis() < bis && antwort.length() < 1200) {
      if (c.available()) { antwort += (char)c.read(); letzte = millis(); }
      else if (millis() - letzte > 500) break;
      else warten(2);
    }
  }
  anmeldungRoh = "Code " + String(code) + " Rumpf[" + antwort.substring(0, 80) + "]";
  return code;
}

// Einen Wert aus einer JSON-Antwort holen, ohne Parser: "name":"wert"
static String jsonWert(const String& quelle, const char* name) {
  String such = String("\"") + name + "\":\"";
  int p = quelle.indexOf(such);
  if (p < 0) return "";
  p += such.length();
  int e = quelle.indexOf('"', p);
  return e < 0 ? "" : quelle.substring(p, e);
}

static void anmeldungMerken(bool ok, const String& text) {
  anmeldungOk = ok;
  anmeldungText = text;
  anmeldungZuletzt = millis() ? millis() : 1;
  anmeldungPause = ok ? ANMELDUNG_TAG_MS : ANMELDUNG_PAUSE_MS;
  Serial.print("Anmeldung: ");
  Serial.println(text);
}

static void haAnmelden() {
  if (!adresseDa() || anmeldungLaeuft) return;
  if (anmeldungFruehestens && (long)(millis() - anmeldungFruehestens) < 0) return;
  if (anmeldungZuletzt != 0 && millis() - anmeldungZuletzt < anmeldungPause) return;
  anmeldungLaeuft = true;

  WiFiClient c;
  c.setConnectionTimeout(5000);
  if (!c.connect(HA_HOST, HA_PORT)) {
    anmeldungLaeuft = false;
    if (anmeldungZuFrueh()) {
      // Die Verbindung ist noch jung: gleich noch einmal, ohne Befund.
      anmeldungFruehestens = millis() + ANMELDUNG_SCHONZEIT_MS;
      Serial.println("Anmeldung: noch kein Kontakt, Verbindung ist jung - neuer Versuch");
      return;
    }
    anmeldungMerken(false, "Home Assistant nicht erreichbar");
    return;
  }

  String antwort;
  anmeldungSchritt = 1;
  int code = haSchritt(c, "/api/config/config_entries/flow", "{\"handler\":\"ha_wecker\"}", antwort);
  if (code == 401) { c.stop(); anmeldungLaeuft = false; anmeldungMerken(false, "Token abgelehnt (401)"); return; }
  if (code != 200) {
    c.stop();
    anmeldungLaeuft = false;
    if (!code && anmeldungZuFrueh()) {
      anmeldungFruehestens = millis() + ANMELDUNG_SCHONZEIT_MS;
      Serial.println("Anmeldung: keine Antwort, Verbindung ist jung - neuer Versuch");
      return;
    }
    anmeldungMerken(false, "Antwort " + String(code) + " auf den Einrichtungsablauf");
    return;
  }

  const String flow = jsonWert(antwort, "flow_id");
  if (!flow.length()) { c.stop(); anmeldungLaeuft = false; anmeldungMerken(false, "keine flow_id in der Antwort"); return; }
  const String pfad = "/api/config/config_entries/flow/" + flow;

  anmeldungSchritt = 2;
  code = haSchritt(c, pfad, "{\"next_step_id\":\"saeule\"}", antwort);
  if (code != 200 || antwort.indexOf("\"step_id\":\"saeule\"") < 0) {
    c.stop();
    anmeldungLaeuft = false;
    if (!code && anmeldungZuFrueh()) {
      anmeldungFruehestens = millis() + ANMELDUNG_SCHONZEIT_MS;
      Serial.println("Anmeldung: Abbruch in Schritt 2, Verbindung ist jung - neuer Versuch");
      return;
    }
    anmeldungMerken(false, "HA Wecker kennt keine Signalsaeule (Antwort " + String(code) + ")");
    return;
  }

  const String ip = WiFi.localIP().toString();
  anmeldungSchritt = 3;
  code = haSchritt(c, pfad, "{\"name\":\"Signalsaeule\",\"host\":\"" + ip + "\"}", antwort);
  c.stop();
  anmeldungLaeuft = false;
  const bool neu = antwort.indexOf("\"type\":\"create_entry\"") >= 0;
  const bool schon = antwort.indexOf("already_configured") >= 0;
  if (code == 200 && (neu || schon)) {
    anmeldungMerken(true, ip + (neu ? " - Geraet neu angelegt" : " - Adresse steht"));
    return;
  }
  if (!code && anmeldungZuFrueh()) {
    anmeldungFruehestens = millis() + ANMELDUNG_SCHONZEIT_MS;
    Serial.println("Anmeldung: Abbruch in Schritt 3, Verbindung ist jung - neuer Versuch");
    return;
  }
  anmeldungMerken(false, "abgelehnt (" + String(code) + "): " + antwort.substring(0, 60));
}

// Laufen die Server schon? Sie duerfen genau einmal gestartet werden, und sie
// MUESSEN gestartet werden, sobald eine Verbindung steht - egal wann sie
// zustande kam. Daran hing ein Fehler, der die Saeule stumm im Netz stehen
// liess: schaffte WiFi.begin() die Verbindung nicht in seinen zehn Sekunden,
// sondern kurz danach von selbst, dann kehrte wlanVerbinden() beim naechsten
// Aufruf gleich oben wieder um ("schon verbunden") und server.begin() wurde
// nie gerufen. Die Saeule hatte eine IP und antwortete auf nichts, bis man
// ihr den Strom nahm. Am 18.11.2026 genau so passiert - der Weckruf lief
// ohne Saeule.
static bool serverLaeuft = false;

// Hat die Verbindung schon eine Adresse? Nach einem Neuverbinden steht
// WL_CONNECTED, bevor DHCP fertig ist; die Selbstanmeldung braucht die
// Adresse, der Server nicht - er lauscht im Koprozessor auf allen.
static bool adresseDa() {
  return WiFi.status() == WL_CONNECTED && WiFi.localIP()[0] != 0;
}

// **Der Server wird gestartet, sobald die Verbindung steht - ohne Bedingung.**
// Am 21.11.2026 habe ich hier `adresseDa()` verlangt, weil die Logzeile
// "Server laeuft, IP 0.0.0.0" haesslich war. Das war ein schwerer Fehler:
// kam die Adresse nicht (oder erst viel spaeter), wurde der Server **nie**
// gestartet, und die Saeule stand mit Verbindung im Netz, antwortete auf Ping
// und lehnte jede Anfrage auf Port 80 und 8081 ab - von 16:27 bis 17:09, bis
// Max ihr den Strom nahm. Eine haessliche Logzeile ist dagegen nichts.
static void serverSicherstellen() {
  if (serverLaeuft || WiFi.status() != WL_CONNECTED) return;
  server.begin();
  sseServer.begin();
  serverLaeuft = true;
  Serial.print("Server laeuft, IP ");
  Serial.println(WiFi.localIP());
  anmeldungZuletzt = 0;     // nach jedem Verbinden einmal anmelden
  anmeldungFruehestens = millis() + ANMELDUNG_SCHONZEIT_MS;
  verbundenSeit = millis();
}

// Den WLAN-Baustein (ESP32-S3) ganz neu starten - mehr als WiFi.end(), das nur sein WLAN zuruecksetzt.
static void wlanHartNeustart() {
  wlanHart++;
  Serial.println("WLAN-Baustein wird ganz neu gestartet (AT+RESET)");
  std::string antwort;
  modem.begin();
  modem.write(std::string(PROMPT(_RESET)), antwort, "%s", CMD(_RESET));
  serverLaeuft = false;
  for (uint8_t i = 0; i < 10; i++) { delay(500); wdFrisch(); }    // er braucht ein paar Sekunden
}

// Kommt die Saeule selbst noch hinaus? Zum Router oder zu Home Assistant - eines genuegt.
static bool netzGeht() {
  WiFiClient c;
  c.setConnectionTimeout(3000);
  bool ok = c.connect(WiFi.gatewayIP(), 80);
  c.stop();
  wdFrisch();
  if (!ok) {
    ok = c.connect(HA_HOST, HA_PORT);
    c.stop();
    wdFrisch();
  }
  return ok;
}

static void wlanVerbinden() {
  if (WiFi.status() == WL_CONNECTED) {
    serverSicherstellen();        // nachziehen, falls er noch nicht laeuft
    return;
  }
  wlanVersuche++;
  Serial.print("WLAN ");
  Serial.print(WLAN_SSID);
  Serial.print(" (Versuch ");
  Serial.print(wlanVersuche);
  Serial.print(") ");
  WiFi.setHostname(HOSTNAME);
#ifdef TEST_SPAETE_VERBINDUNG
  // Nur fuer den Nachweis am Tisch: die Antwort des Koprozessors auf den
  // Verbindungsbefehl kommt nach ~9,6 s. Mit 3 s Frist laeuft sie ab, und die
  // Verbindung steht erst danach - genau die Lage eines langsamen Kaltstarts.
  modem.timeout(3000);
#endif
  WiFi.begin(WLAN_SSID, WLAN_PASS);
#ifdef TEST_SPAETE_VERBINDUNG
  modem.timeout(MODEM_TIMEOUT);
#endif
  for (int i = 0; i < 20 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    Serial.print(".");
    wdFrisch();            // der Aufbau darf zehn Sekunden brauchen
  }
  if (WiFi.status() == WL_CONNECTED) {
    // Auf die Adresse warten: DHCP braucht nach dem Verbinden noch einen
    // Augenblick, und ohne Adresse ist die Verbindung nichts wert.
    for (uint8_t i = 0; i < 20 && WiFi.localIP()[0] == 0; i++) { delay(250); wdFrisch(); }
    Serial.print(" verbunden, RSSI ");
    Serial.print(WiFi.RSSI());
    Serial.print(", IP ");
    Serial.println(WiFi.localIP());
    wlanFehl = 0;
    if (!wlanFw[0]) { strncpy(wlanFw, WiFi.firmwareVersion(), sizeof(wlanFw) - 1); wlanFw[sizeof(wlanFw) - 1] = 0; }
    // Einen Schalter fuer den Stromsparbetrieb hat WiFiS3 nicht (anders als
    // WiFiNINA): nichts abzuschalten, der Koprozessor entscheidet selbst.
    serverSicherstellen();
  } else {
    Serial.println(" nicht erreichbar");
    // Der Koprozessor bleibt sonst in seinem halben Zustand haengen und
    // scheitert auch dann weiter, wenn das Netz laengst wieder da ist.
    if (++wlanFehl >= WLAN_FEHL_BIS_NEUSTART) {
      wlanFehl = 0;
      wlanNeustarts++;
      wlanHartNeustart();        // nie mehr WiFi.end(): danach nehmen die Server nichts mehr an
    }
  }
}

// ------------------------------------------------------------------- JSON

static String jsonText(const char* s) {
  String out = "\"";
  for (const char* p = s; *p; p++) {
    if (*p == '"' || *p == '\\') { out += '\\'; out += *p; }
    else if (*p == '\n') out += "\\n";
    else if (*p == '\r') out += "\\r";
    else if (*p == '\t') out += "\\t";
    else if ((unsigned char)*p < 0x20) out += ' ';   // sonst zerbricht das JSON
    else out += *p;
  }
  out += '"';
  return out;
}

// --------------------------------------------------------- Funklage

// Die Saeule kommt an ihrem Platz nur mit -73 bis -78 dBm ins Netz, der
// 3D-Drucker im selben Zimmer mit -57. Um das zu beurteilen, muss man dort
// messen, wo die Saeule steht - also misst sie selbst. Der Scan dauert ein
// paar Sekunden und laeuft nur auf Anforderung.
//
// Die Liste geht **seriell** raus und nicht in die Antwort: der Heap hat rund
// drei Kilobyte frei, und ein langer String waere hier das Riskantere. Ueber
// HTTP kommt die Kurzfassung - wie viele Netze, der eigene Pegel, und wie
// stark das eigene Netz am besten zu haben waere.
static void wlanVerbinden();            // steht weiter unten

static int8_t  funkNetze = -1;          // zuletzt gezaehlte Netze, -1 = nie
static int32_t funkEigenBest = 0;       // bester Pegel des eigenen Netzes
static uint8_t funkEigenKanal = 0;      // und auf welchem Kanal er stand
static uint8_t funkEigenAnzahl = 0;     // so oft kam das eigene Netz vor
// WiFiS3 sagt nicht, auf welchem Kanal die laufende Verbindung steht. Der
// Scan sagt es: der Eintrag mit unserer BSSID ist der Zugangspunkt, an dem
// wir wirklich haengen - und das ist bei mehreren Repeatern die eigentliche
// Frage.
static uint8_t funkMeinKanal = 0;
static int32_t funkMeinRssi = 0;
static uint32_t funkZuletzt = 0;        // wann gescannt wurde (millis)
// Gescannt wird **nach** der Antwort, nicht davor: der Scan nimmt dem
// Koprozessor die Verbindung, und damit war auch die offene Anfrage weg -
// der Aufrufer bekam nie eine Antwort (am 21.11.2026 gemessen). Darum merkt
// der Endpunkt den Wunsch nur an, die Schleife fuehrt ihn aus, und die Zahlen
// holt man mit dem naechsten /api/state ab (wie bei der Selbstdiagnose).
static bool funkWunsch = false;

static void funkMessen() {
  Serial.println("Funklage: Scan laeuft");
  wdFrisch();              // der Scan dauert ein paar Sekunden
  int8_t n = WiFi.scanNetworks();
  funkNetze = n;
  funkZuletzt = millis();
  funkEigenBest = 0;
  funkEigenKanal = 0;
  funkEigenAnzahl = 0;
  funkMeinKanal = 0;
  funkMeinRssi = 0;
  uint8_t meine[6] = {0};
  if (WiFi.status() == WL_CONNECTED) WiFi.BSSID(meine);
  if (n <= 0) {
    Serial.println("Funklage: kein Netz gefunden");
    return;
  }
  Serial.print("Funklage: ");
  Serial.print(n);
  Serial.println(" Netze");
  for (int8_t i = 0; i < n; i++) {
    const char* ssid = WiFi.SSID(i);
    const int32_t rssi = WiFi.RSSI(i);
    const uint8_t kanal = WiFi.channel(i);
    uint8_t bssid[6] = {0};
    WiFi.BSSID(i, bssid);
    char zeile[96];
    snprintf(zeile, sizeof(zeile),
             "  %-22s K%-3u %4ld dBm  %02X:%02X:%02X:%02X:%02X:%02X",
             ssid ? ssid : "?", (unsigned)kanal, (long)rssi,
             bssid[0], bssid[1], bssid[2], bssid[3], bssid[4], bssid[5]);
    Serial.println(zeile);
    wdFrisch();
    if (ssid && strcmp(ssid, WLAN_SSID) == 0) {
      funkEigenAnzahl++;
      if (!funkEigenBest || rssi > funkEigenBest) {
        funkEigenBest = rssi;
        funkEigenKanal = kanal;
      }
      if (memcmp(meine, bssid, 6) == 0) {
        funkMeinKanal = kanal;
        funkMeinRssi = rssi;
        Serial.println("    ^ daran haengt die Saeule gerade");
      }
    }
  }
  Serial.print("Funklage: eigenes Netz ");
  Serial.print(funkEigenAnzahl);
  Serial.print("x, bester Pegel ");
  Serial.print(funkEigenBest);
  Serial.print(" dBm auf Kanal ");
  Serial.println(funkEigenKanal);
}

// Der Scan kostet die Verbindung: der Koprozessor des R4 schaltet dafuer in
// den Suchbetrieb und kommt ohne Zutun erst beim naechsten Anlauf zurueck.
// Darum gleich wieder verbinden, statt die Saeule bis zu zwanzig Sekunden
// aus dem Netz zu nehmen (am 21.11.2026 gemessen).
static void funkMessenUndZurueck() {
  funkMessen();
  if (WiFi.status() != WL_CONNECTED) wlanVerbinden();
}

// Ein Schritt des Updates: bei Fehler merken, wo und mit welcher Zahl.
static bool updateOk(const char* schritt, int code, bool groesse = false) {
  Serial.print("  ");
  Serial.print(schritt);
  Serial.print(": ");
  Serial.println(code);
  if (groesse ? code > 0 : code == OTAUpdate::OTA_ERROR_NONE) return true;
  updateStand = "fehler";
  updateSchritt = schritt;
  updateCode = code;
  return false;
}

static void updateFahren() {
  updateWunsch = false;
  const bool wdWar = wdScharf;
  wdScharf = false;                    // das Laden blockiert, siehe oben
  // Alles aus, bevor der Hauptprozessor ueberschrieben wird: ein Ton, der
  // waehrend des Aufspielens stehen bleibt, piept bis zum Neustart.
  noInterrupts();
  testAn = false; tonAn = false; tonTakt = 0; piepSchritte = 0; warnAn = false;
  autoModus = false;
  manuellTaktAus();
  for (uint8_t i = 0; i < ANZAHL; i++) { manuell[i] = false; setzen(i, false); }
  interrupts();

  if (updateOk("begin", ota.begin(UPDATE_DATEI))
      && updateOk("laden", ota.download(updateUrl, UPDATE_DATEI), true)
      && updateOk("pruefen", ota.verify())
      && updateOk("aufspielen", ota.update(UPDATE_DATEI))) {
    // Der WLAN-Prozessor startet uns jetzt neu. Kommt nichts, selbst gehen.
    Serial.println("  aufgespielt, warte auf den Neustart");
    Serial.flush();
    delay(15000);
    NVIC_SystemReset();
  }
  Serial.print("Update gescheitert bei ");
  Serial.println(updateSchritt);
  wdFrisch();
  wdScharf = wdWar;
}

static bool sollAn(uint8_t i) {
  // Der Ton zuerst: im Testmodus laeuft alles, nur er nicht
  if (i == IDX_TON) return tonAn;
  if (testAn) return true;
  if (i == IDX_WARN) return warnAn;
  if (!autoModus) return manuell[i];
  return (sollMaske(status) >> i) & 1;
}

static String stateJson() {
  String s;
  s.reserve(3200);   // so gross wird es wirklich; mehr anzufordern kostet nur Platz
  s += "{\"name\":\"Signals\xc3\xa4ule\",\"typ\":\"saeule\",\"version\":\"" + String(VERSION) + "\"";
  s += ",\"mac\":\"";
  uint8_t mac[6];
  WiFi.macAddress(mac);
  char puffer[20];
  snprintf(puffer, sizeof(puffer), "%02X:%02X:%02X:%02X:%02X:%02X",
           mac[5], mac[4], mac[3], mac[2], mac[1], mac[0]);
  s += puffer;
  s += "\",\"ip\":\"" + WiFi.localIP().toString() + "\"";
  s += ",\"rssi\":" + String(WiFi.RSSI());
  s += ",\"uptime_s\":" + String(millis() / 1000);
  s += ",\"events_port\":" + String(SSE_PORT);
  s += ",\"ram_frei\":" + String(freierRam());
  s += ",\"schleife_max_ms\":" + String(schleifeMax);
  s += ",\"takt_max_us\":" + String(taktMaxUs);
  s += ",\"takte\":" + String(taktZaehler);
  schleifeMax = 0;                      // nach dem Ablesen neu messen
  taktMaxUs = 0;
  s += ",\"phase\":\"" + String(phase == PH_BETRIEB ? "betrieb" : "start") + "\"";
  s += ",\"modus\":\"" + String(autoModus ? "auto" : "manuell") + "\"";
  s += ",\"status\":\"" + String(STATUS_ID[status]) + "\"";
  s += ",\"status_name\":" + jsonText(STATUS_NAME[status]);
  s += ",\"wechsel\":" + String(imWechsel() || inRuhephase() ? "true" : "false");
  s += ",\"warn\":" + String(warnAn ? "true" : "false");
  s += ",\"warn_vom_alarm\":" + String(warnVomAlarm ? "true" : "false");
  s += ",\"ton\":" + String(tonAn ? "true" : "false");
  s += ",\"test\":" + String(testAn ? "true" : "false");

  s += ",\"status_liste\":[";
  for (uint8_t i = 0; i < STATUS_ANZAHL; i++) {
    if (i) s += ",";
    s += "{\"id\":\"" + String(STATUS_ID[i]) + "\",\"name\":" + jsonText(STATUS_NAME[i]) + "}";
  }
  s += "]";

  s += ",\"diagnose\":{\"laeuft\":" + String(diagLaeuft() ? "true" : "false");
  s += ",\"fertig\":" + String(diagFertig ? "true" : "false");
  s += ",\"ok\":" + String(diagAllesOk() ? "true" : "false");
  s += ",\"vor_s\":" + String(diagFertig ? (millis() - diagEnde) / 1000 : 0);
  s += ",\"punkte\":[";
  for (uint8_t i = 0; i < diagAnzahl; i++) {
    if (i) s += ",";
    s += "{\"name\":" + jsonText(diag[i].name);
    s += ",\"ok\":" + String(diag[i].ok);
    s += ",\"text\":" + jsonText(diag[i].text) + "}";
  }
  s += "]}";

  s += ",\"stunde\":" + String(stundeJetzt());
  s += ",\"nachtruhe\":" + String(nachtruhe() ? "true" : "false");
  // Diagnose sparsam: jedes Feld kostet Heap, und zwischen Stapel und Haufen
  // liegen nur wenige Kilobyte. Was nichts zu sagen hat, bleibt weg.
  s += ",\"ohne_netz\":" + String(ohneNetz() ? "true" : "false");
  s += ",\"wlan_versuche\":" + String(wlanVersuche);
  s += ",\"wlan_neustarts\":" + String(wlanNeustarts);
  s += ",\"stille_neustarts\":" + String(stilleNeustarts);
  s += ",\"wlan_hart\":" + String(wlanHart);
  s += ",\"stille_geprueft\":" + String(stilleGeprueft);
  s += ",\"wlan_fw\":\"" + String(wlanFw) + "\"";
  s += ",\"ram_neustarts\":" + String(ramNeustarts);
  s += ",\"dhcp_fehl\":" + String(dhcpFehl);
  s += ",\"adresse_fest\":" + String(adresseFest ? "true" : "false");
  s += ",\"start_grund\":" + jsonText(startGrund);
  s += ",\"update\":{\"stand\":\"" + String(updateStand) + "\",\"schritt\":\"" + String(updateSchritt)
       + "\",\"code\":" + String(updateCode) + "}";
  if (funkNetze >= 0) {
    s += ",\"funk\":{\"netze\":" + String(funkNetze);
    s += ",\"eigen_best\":" + String(funkEigenBest);
    s += ",\"eigen_kanal\":" + String(funkEigenKanal);
    s += ",\"eigen_anzahl\":" + String(funkEigenAnzahl);
    s += ",\"vor_s\":" + String((millis() - funkZuletzt) / 1000) + "}";
  }
  s += ",\"ha_anmeldung\":{\"ok\":" + String(anmeldungOk ? "true" : "false");
  s += ",\"text\":" + jsonText(anmeldungText.c_str());
  s += ",\"schritt\":" + String(anmeldungSchritt);
  s += ",\"roh\":" + jsonText(anmeldungRoh.c_str()) + "}";
  s += ",\"relais\":[";
  for (uint8_t i = 0; i < ANZAHL; i++) {
    if (i) s += ",";
    s += "{\"nr\":" + String(LEUCHTEN[i].nr);
    s += ",\"gpio\":" + String(LEUCHTEN[i].pin);
    s += ",\"name\":" + jsonText(LEUCHTEN[i].name);
    s += ",\"rolle\":\"" + String(ROLLE_ID[LEUCHTEN[i].rolle]) + "\"";
    s += ",\"farbe\":\"" + String(LEUCHTEN[i].farbe) + "\"";
    s += ",\"defekt\":false";
    s += ",\"an\":" + String(sollAn(i) ? "true" : "false");       // logischer Zustand
    s += ",\"live\":" + String(istAn[i] ? "true" : "false");      // was gerade leuchtet
    s += ",\"pegel\":" + String(digitalRead(LEUCHTEN[i].pin));
    const bool led = LEUCHTEN[i].rolle == R_NOTHALT;
    bool getaktet = (i < STUFEN && manuellTakt[i] && !autoModus)
                    || (i == IDX_TON && tonAn && tonTakt)
                    || (led && warnAn && nothaltLedTakt);
    s += ",\"muster\":\"" + String(!sollAn(i) ? "aus" : getaktet ? "takt" : "dauer") + "\"";
    if (i == IDX_TON) {
      // Beim Ton steht der Takt immer da (0 = Dauerton): daran erkennt Home
      // Assistant, dass diese Firmware den Ton im Takt kann.
      s += ",\"takt_ms\":" + String(tonAn ? tonTakt : 0);
    } else if (led) {
      s += ",\"takt_ms\":" + String(warnAn ? nothaltLedTakt : 0);
    } else if (getaktet) {
      s += ",\"takt_ms\":" + String(manuellTakt[i]);
      s += ",\"versatz_ms\":" + String(manuellVersatz[i]);
    }
    s += ",\"rest_s\":-1}";
  }
  s += "]}";
  return s;
}

// Kurzfassung fuer das Dashboard - wird zwei Mal pro Sekunde abgefragt
static String liveJson() {
  String s;
  s.reserve(300);
  s += "{\"modus\":\"" + String(autoModus ? "auto" : "manuell") + "\"";
  s += ",\"status\":\"" + String(STATUS_ID[status]) + "\"";
  s += ",\"wechsel\":" + String(imWechsel() || inRuhephase() ? "true" : "false");
  s += ",\"warn\":" + String(warnAn ? "true" : "false");
  s += ",\"warn_vom_alarm\":" + String(warnVomAlarm ? "true" : "false");
  s += ",\"ton\":" + String(tonAn ? "true" : "false");
  s += ",\"test\":" + String(testAn ? "true" : "false");
  s += ",\"phase\":\"" + String(phase == PH_BETRIEB ? "betrieb" : "start") + "\"";
  s += ",\"diag\":" + String(diagLaeuft() ? "true" : "false");
  s += ",\"live\":[";
  for (uint8_t i = 0; i < ANZAHL; i++) {
    if (i) s += ",";
    s += istAn[i] ? "1" : "0";
  }
  s += "],\"soll\":[";
  for (uint8_t i = 0; i < ANZAHL; i++) {
    if (i) s += ",";
    s += sollAn(i) ? "1" : "0";
  }
  // zurueckgelesener Pin: zeigt auch ohne angeschlossenes Modul, ob der
  // Arduino wirklich geschaltet hat
  s += "],\"pegel\":[";
  for (uint8_t i = 0; i < ANZAHL; i++) {
    if (i) s += ",";
    s += String(digitalRead(LEUCHTEN[i].pin));
  }
  s += "]}";
  return s;
}

// --------------------------------------------------------- Ereignisstrom

static const uint8_t SSE_MAX = 3;
static WiFiClient sseKlienten[SSE_MAX];
static unsigned long sseLeben = 0;
static uint32_t letzteSignatur = 0xFFFFFFFFu;

static void sseSenden() {
  // Erst nachsehen, ob ueberhaupt jemand zuhoert: ohne Klienten war das
  // bisher ein JSON von 3,8 kB bei jeder Aenderung, umsonst.
  uint8_t offen = 0;
  for (uint8_t i = 0; i < SSE_MAX; i++)
    if (sseKlienten[i] && sseKlienten[i].connected()) offen++;
  if (!offen) return;
  const String daten = stateJson();        // einmal bauen, nicht verketten
  for (uint8_t i = 0; i < SSE_MAX; i++) {
    if (sseKlienten[i] && sseKlienten[i].connected()) {
      sseKlienten[i].print("data: ");
      sseKlienten[i].print(daten);
      sseKlienten[i].print("\n\n");
    }
  }
}

// Nur der logische Zustand loest einen Push aus - das Blinken selbst nicht,
// sonst flattert Home Assistant im Sekundentakt. Als Zahl, nicht als String:
// die Signatur wird in jedem Schleifendurchlauf gebildet, und ein String waere
// dafuer hundert Mal in der Sekunde eine Speicheranforderung.
static uint32_t signatur() {
  uint32_t s = 0;
  s = (s << 1) | (autoModus ? 1u : 0u);
  s = (s << 3) | (uint32_t)status;
  s = (s << 1) | (warnAn ? 1u : 0u);
  s = (s << 1) | (warnVomAlarm ? 1u : 0u);
  s = (s << 1) | (testAn ? 1u : 0u);
  s = (s << 1) | (diagLaeuft() ? 1u : 0u);
  s = (s << 1) | (diagFertig ? 1u : 0u);
  s = (s << 1) | (phase == PH_BETRIEB ? 1u : 0u);
  for (uint8_t i = 0; i < ANZAHL; i++) s = (s << 1) | (sollAn(i) ? 1u : 0u);
  return s;
}

static void sseAnnehmen() {
  WiFiClient neu = sseServer.available();
  if (!neu) return;
  neu.setTimeout(40);
  while (neu.available()) {
    String zeile = neu.readStringUntil('\n');
    if (zeile.length() <= 1) break;          // Ende der Kopfzeilen
  }
  // Auch hier nichts zusammenkopieren: Kopf, dann das JSON, dann der Schluss
  neu.print("HTTP/1.1 200 OK\r\n"
            "Content-Type: text/event-stream\r\n"
            "Cache-Control: no-store\r\n"
            "Access-Control-Allow-Origin: *\r\n"
            "Connection: keep-alive\r\n\r\n"
            "retry: 3000\n\n"
            "data: ");
  neu.print(stateJson());
  neu.print("\n\n");

  for (uint8_t i = 0; i < SSE_MAX; i++) {
    if (!sseKlienten[i] || !sseKlienten[i].connected()) {
      sseKlienten[i].stop();
      sseKlienten[i] = neu;
      return;
    }
  }
  neu.stop();     // alle Plaetze belegt
}

static void ssePflegen() {
  // Nicht in jedem Durchlauf nach neuen Klienten fragen: auch das ist jedes
  // Mal eine Uebertragung an den WLAN-Baustein.
  static uint32_t letzteAnnahme = 0;
  if (millis() - letzteAnnahme > 250) {
    letzteAnnahme = millis();
    sseAnnehmen();
  }
  // Ein offener Ereignisstrom ist KEIN Lebenszeichen mehr (1.29.0): ein toter Socket meldet weiter
  // "verbunden". Es zaehlen nur Anfragen, die wirklich ankommen (httpBedienen).
  uint32_t jetzt = signatur();
  if (jetzt != letzteSignatur) {
    letzteSignatur = jetzt;
    sseSenden();
  }
  if (millis() - sseLeben > 15000) {         // Lebenszeichen alle 15 s
    sseLeben = millis();
    for (uint8_t i = 0; i < SSE_MAX; i++)
      if (sseKlienten[i] && sseKlienten[i].connected()) sseKlienten[i].print(": ping\n\n");
  }
}

// ------------------------------------------------------------------- HTTP

static String argWert(const String& ziel, const char* name) {
  int fz = ziel.indexOf('?');
  if (fz < 0) return "";
  String such = String(name) + "=";
  int p = ziel.indexOf("?" + such);
  if (p < 0) p = ziel.indexOf("&" + such);
  if (p < 0) return "";
  p += such.length() + 1;
  int ende = ziel.indexOf('&', p);
  return ende < 0 ? ziel.substring(p) : ziel.substring(p, ende);
}

static bool wahr(const String& v) {
  return v == "1" || v.equalsIgnoreCase("true") || v.equalsIgnoreCase("on") || v.equalsIgnoreCase("an");
}

// Jede einzelne Schreiboperation auf einen WiFiClient ist beim UNO R4 eine
// eigene Uebertragung an den WLAN-Baustein. Sechs println fuer den Kopf haben
// die Schleife rund 150 ms gekostet und das Blinken sichtbar stolpern lassen.
// Darum wird alles vorher zusammengebaut und in einem Stueck geschrieben.
static String kopfBauen(int code, const char* typ, long laenge) {
  String k;
  k.reserve(180);
  k += "HTTP/1.1 ";
  k += code;
  k += (code == 200 ? " OK" : (code == 404 ? " Not Found" : " Bad Request"));
  k += "\r\nContent-Type: ";
  k += typ;
  if (laenge >= 0) {
    k += "\r\nContent-Length: ";
    k += laenge;
  }
  k += "\r\nCache-Control: no-store";
  k += "\r\nAccess-Control-Allow-Origin: *";
  k += "\r\nConnection: close\r\n\r\n";
  return k;
}

static void sendeJson(WiFiClient& c, int code, const String& body) {
  // Kopf und Rumpf **nacheinander** schreiben, nicht erst zusammenkopieren.
  // Die Kopie verdoppelte den Bedarf: 3,8 kB JSON wurden zu 7,6 kB auf einem
  // Geraet, bei dem zwischen Stapel und Haufen nur 2,6 kB Platz waren. Genau
  // daran ist die Saeule am 21.11.2026 jede Minute abgestuerzt (Start-Grund
  // "Software", also ein Absturz, kein Haenger) - und zwar erst, seit das
  // JSON an einem Tag um fuenfzehn Felder gewachsen war.
  const String kopf = kopfBauen(code, "application/json; charset=utf-8", body.length());
  c.write((const uint8_t*)kopf.c_str(), kopf.length());
  c.write((const uint8_t*)body.c_str(), body.length());
}

static void sendeSeite(WiFiClient& c) {
  size_t laenge = strlen(SEITE);
  String kopf = kopfBauen(200, "text/html; charset=utf-8", (long)laenge);
  c.write((const uint8_t*)kopf.c_str(), kopf.length());
  const size_t HAPPEN = 1460;        // eine TCP-Nutzlast je Schreibvorgang
  for (size_t p = 0; p < laenge; p += HAPPEN) {
    size_t n = laenge - p;
    if (n > HAPPEN) n = HAPPEN;
    c.write((const uint8_t*)(SEITE + p), n);
    takten();          // zwoelf Kilobyte dauern - das Blinken laeuft weiter
  }
}

static void httpBedienen() {
  WiFiClient c = server.available();
  if (!c) return;
  letzteAnfrage = millis();      // jemand spricht mit uns: alles in Ordnung
  stilleFolge = 0;
  stilleSeit = 0;

  // Kurze Frist: ohne sie wartet readStringUntil bis zu einer vollen Sekunde
  // auf einen Klienten, der nichts mehr schickt - und so lange stuende das
  // Blinken still.
  c.setTimeout(40);
  String zeile1 = c.readStringUntil('\n');
  takten();
  while (c.available()) {                      // Kopfzeilen verwerfen
    String z = c.readStringUntil('\n');
    if (z.length() <= 1) break;
  }
  takten();
  zeile1.trim();
  int l1 = zeile1.indexOf(' ');
  int l2 = zeile1.indexOf(' ', l1 + 1);
  if (l1 < 0 || l2 < 0) { c.stop(); return; }
  String methode = zeile1.substring(0, l1);
  String ziel = zeile1.substring(l1 + 1, l2);
  // Hat jemand etwas gestellt, holt die Saeule keine Vorfuehrung mehr nach:
  // wer selbst stellt, will selbst stellen (siehe nachholenPruefen()).
  if (methode == "POST") unberuehrt = false;
  String pfad = ziel;
  int fz = pfad.indexOf('?');
  if (fz >= 0) pfad = pfad.substring(0, fz);


  if (pfad == "/" || pfad == "/index.html") {
    sendeSeite(c);
  } else if (pfad == "/api/state") {
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/live") {
    sendeJson(c, 200, liveJson());
  } else if (pfad == "/api/ping") {
    sendeJson(c, 200, "{\"ok\":true,\"name\":\"Signalsaeule\",\"typ\":\"saeule\"}");
  } else if (pfad == "/api/modus") {
    String m = argWert(ziel, "modus");
    if (m == "auto" || m == "manuell") {
      bool neu = (m == "auto");
      if (neu != autoModus) {
        if (neu) {
          autoModus = true;
          statusSetzen(status, true, true);     // Status noch einmal ansagen
        } else {
          // das laufende Bild einfrieren: sollAn() noch in Auto auswerten
          for (uint8_t s = 0; s < STUFEN; s++) manuell[s] = sollAn(s);
          manuellTaktAus();
          autoModus = false;
        }
      }
      sendeJson(c, 200, stateJson());
    } else {
      sendeJson(c, 400, "{\"ok\":false,\"fehler\":\"modus\"}");
    }
  } else if (pfad == "/api/status") {
    String id = argWert(ziel, "status");
    int8_t gefunden = -1;
    for (uint8_t i = 0; i < STATUS_ANZAHL; i++) if (id == STATUS_ID[i]) gefunden = (int8_t)i;
    if (gefunden < 0) {
      sendeJson(c, 400, "{\"ok\":false,\"fehler\":\"status\"}");
    } else {
      // Einen Status zu waehlen heisst, die Saeule soll ihn fahren
      bool warManuell = !autoModus || testAn;
      autoModus = true;
      testAn = false;
      statusSetzen((Status)gefunden, true, warManuell);
      sendeJson(c, 200, stateJson());
    }
  } else if (pfad == "/api/anmelden") {
    anmeldungZuletzt = 0;          // Sperre aufheben, sofort versuchen
    haAnmelden();
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/stufen") {
    // Alle vier Stufen in einem Zug, damit ein Phasenwechsel wirklich
    // gleichzeitig geschieht. Stufe fuer Stufe ueber vier Anfragen sieht man
    // sonst: entweder steht die Saeule kurz dunkel oder es brennen kurz drei
    // Farben zugleich - fuer eine Ampel beides nichts.
    //
    // WICHTIG: Die Werte werden hier erst gelesen und dann gesetzt. argWert()
    // baut Arduino-Strings auf dem Heap, und Speicher anzufordern, waehrend
    // die Unterbrechungen gesperrt sind, laesst den Zeitgeber ausfallen und
    // kann haengen bleiben. Genau daran hing die Saeule am 18.11.2026.
    bool     wunsch[STUFEN];
    uint16_t takte[STUFEN];
    uint16_t versatz[STUFEN];
    uint16_t anDauer[STUFEN];
    bool     bewegt = false;
    for (uint8_t i = 0; i < STUFEN; i++) {
      String w = argWert(ziel, LEUCHTEN[i].farbe);
      takte[i] = versatz[i] = anDauer[i] = 0;
      wunsch[i] = w.length() > 0 && w != "0";
      // "1" heisst dauerhaft an. Eine groessere Zahl ist eine Blinkperiode in
      // ms, und was nach einem Doppelpunkt steht, ist der Versatz in der
      // Periode - "900:300" ist die mittlere Lampe einer Welle.
      if (wunsch[i]) {
        int dp = w.indexOf(':');
        long p = (dp < 0 ? w : w.substring(0, dp)).toInt();
        long v = (dp < 0) ? 0 : w.substring(dp + 1).toInt();
        // Ein dritter Wert (1.30.0) ist die Brenndauer je Periode: "1200:900:300" brennt 300 ms von 1200 -
        // vier Lampen so versetzt ergeben ein Lauflicht, "1500:0:150" einen kurzen Blitz.
        int dp2 = (dp < 0) ? -1 : w.indexOf(':', dp + 1);
        long a = (dp2 < 0) ? 0 : w.substring(dp2 + 1).toInt();
        if (p > 1) {
          if (p > TAKT_MAX_MS) p = TAKT_MAX_MS;
          takte[i] = (uint16_t)p;
          versatz[i] = (uint16_t)(v > 0 ? (v % p) : 0);
          anDauer[i] = (uint16_t)(a > 0 && a < p ? a : 0);
          bewegt = true;
        }
      }
    }
    // Hat sich am Takt etwas geaendert, faengt das neue Bild vorn an - sonst
    // stolpert die erste Periode mitten hinein.
    bool neuesMuster = false;
    for (uint8_t i = 0; i < STUFEN; i++)
      if (takte[i] != manuellTakt[i] || versatz[i] != manuellVersatz[i] || anDauer[i] != manuellAn[i]) neuesMuster = true;
    // Ab hier keine Strings mehr: nur noch Zuweisungen unter der Sperre.
    noInterrupts();
    autoModus = false;
    testAn = false;
    for (uint8_t i = 0; i < STUFEN; i++) {
      manuell[i] = wunsch[i];
      manuellTakt[i] = takte[i];
      manuellVersatz[i] = versatz[i];
      manuellAn[i] = anDauer[i];
    }
    if (bewegt && neuesMuster) manuellAb = millis();
    interrupts();
    sendeJson(c, 200, stateJson());
  } else if (pfad.startsWith("/api/relais/")) {
    int nr = pfad.substring(pfad.lastIndexOf('/') + 1).toInt();
    int8_t i = leuchteIndex(nr);
    if (i < 0) {
      sendeJson(c, 404, "{\"ok\":false,\"fehler\":\"nummer\"}");
    } else {
      bool an = wahr(argWert(ziel, "an"));
      if (LEUCHTEN[i].rolle == R_TON) {
        // Der Tongeber haengt an nichts: nur an- oder ausschalten, und die
        // Betriebsart bleibt, wie sie ist. Mit "blinken=<ms>" piept er im
        // Takt (halb an, halb aus); ohne die Angabe ist es der Dauerton.
        long p = argWert(ziel, "blinken").toInt();
        if (p > 1 && p < TON_TAKT_MIN_MS) p = TON_TAKT_MIN_MS;
        if (p > TAKT_MAX_MS) p = TAKT_MAX_MS;
        tonTakt = (an && p > 1) ? (uint16_t)p : 0;
        tonAb = millis();
        tonAn = an;
      } else if (LEUCHTEN[i].rolle == R_NOTHALT) {
        // Die LED im Not-Halt-Taster: an/aus, mit "blinken=<ms>" im Takt.
        long p = argWert(ziel, "blinken").toInt();
        if (p > 1 && p < NOTHALT_LED_TAKT_MIN_MS) p = NOTHALT_LED_TAKT_MIN_MS;
        if (p > TAKT_MAX_MS) p = TAKT_MAX_MS;
        nothaltLedTakt = (an && p > 1) ? (uint16_t)p : 0;
        nothaltLedAb = millis();
        warnAn = an;
        warnVomAlarm = false;
      } else if (LEUCHTEN[i].rolle == R_WARN) {
        // Warnleuchte gilt in beiden Betriebsarten. Von Hand geschaltet gilt
        // das auch waehrend eines Alarms - der Alarm hat sie dann abgegeben.
        warnAn = an;
        warnVomAlarm = false;
      } else {
        if (autoModus) {                  // von Hand schalten heisst manuell
          for (uint8_t s = 0; s < STUFEN; s++) manuell[s] = sollAn(s);
          manuellTaktAus();
          autoModus = false;
              }
        manuell[i] = an;
        if (i < STUFEN) { manuellTakt[i] = 0; manuellVersatz[i] = 0; manuellAn[i] = 0; }
        testAn = false;
      }
      sendeJson(c, 200, stateJson());
    }
  } else if (pfad == "/api/piep") {
    // Quittungston, danach ist der Ausgang wieder aus. Der Dauerton des
    // Schalters bleibt davon unberuehrt. Ohne "muster" gilt PIEP_MUSTER.
    uint16_t dauern[PIEP_SCHRITTE_MAX];
    uint8_t  anzahl = 0;
    String muster = argWert(ziel, "muster");
    if (muster.length()) {
      int von = 0;
      while (von <= (int)muster.length() && anzahl < PIEP_SCHRITTE_MAX) {
        int komma = muster.indexOf(',', von);
        String teil = (komma < 0) ? muster.substring(von) : muster.substring(von, komma);
        long wert = teil.toInt();
        if (wert > 0) dauern[anzahl++] = (uint16_t)wert;
        if (komma < 0) break;
        von = komma + 1;
      }
    }
    if (anzahl == 0) {
      uint8_t n = (uint8_t)(sizeof(PIEP_MUSTER) / sizeof(PIEP_MUSTER[0]));
      for (uint8_t i = 0; i < n && i < PIEP_SCHRITTE_MAX; i++) dauern[anzahl++] = PIEP_MUSTER[i];
    }
    piepMuster(dauern, anzahl);
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/test") {
    bool an = wahr(argWert(ziel, "an"));
    if (an != testAn) {
      testSeit = millis();
      testAn = an;
      if (!an) statusSetzen(status, false);
    }
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/spur") {
    if (methode == "POST") {
      bool an = wahr(argWert(ziel, "an"));
      spurLaeuft = false;
      if (an) spurAnzahl = 0;      // nur beim Starten leeren, nicht beim Anhalten
      spurLaeuft = an;
      sendeJson(c, 200, String("{\"ok\":true,\"laeuft\":") + (spurLaeuft ? "true" : "false") + "}");
    } else {
      String s;
      s.reserve(3200);
      s += "{\"laeuft\":" + String(spurLaeuft ? "true" : "false");
      s += ",\"anzahl\":" + String(spurAnzahl) + ",\"spur\":[";
      uint32_t null_ = spurAnzahl ? spur[0].t : 0;
      for (uint16_t i = 0; i < spurAnzahl; i++) {
        if (i) s += ",";
        s += "[" + String(spur[i].t - null_) + "," + String(spur[i].muster) + "]";
      }
      s += "]}";
      sendeJson(c, 200, s);
    }
  } else if (pfad == "/api/update") {
    const String url = argWert(ziel, "url");
    if (!url.startsWith("http://") || url.length() >= sizeof(updateUrl)) {
      sendeJson(c, 400, "{\"ok\":false,\"fehler\":\"url\"}");
    } else if (updateWunsch) {
      sendeJson(c, 409, "{\"ok\":false,\"fehler\":\"laeuft\"}");
    } else {
      url.toCharArray(updateUrl, sizeof(updateUrl));
      updateWunsch = true;
      updateAb = millis();
      updateStand = "laeuft";
      updateSchritt = "";
      updateCode = 0;
      Serial.print("Update ueber Funk: ");
      Serial.println(updateUrl);
      sendeJson(c, 200, "{\"ok\":true,\"update\":true}");
    }
  } else if (pfad == "/api/neustart") {
    neustartWunsch = true;
    neustartAb = millis();
    Serial.println("Neustart auf Zuruf");
    sendeJson(c, 200, "{\"ok\":true,\"neustart\":true}");
  } else if (pfad == "/api/funk") {
    // Scan am Standort der Saeule. Die Liste steht seriell, hier die Zahlen.
    funkWunsch = true;
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/diagnose") {
    if (!diagLaeuft()) diagnoseStarten();
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/alarm/stop") {
    testAn = false;
    warnAn = false;
    warnVomAlarm = false;
    nothaltLedTakt = 0;
    tonAn = false;
    tonTakt = 0;
    piepSchritte = 0;
    piepIndex = 0;
    piepAn = false;
    autoModus = false;
    for (uint8_t s = 0; s < STUFEN; s++) manuell[s] = false;
    manuellTaktAus();
    sendeJson(c, 200, stateJson());
  } else {
    sendeJson(c, 404, "{\"ok\":false,\"fehler\":\"unbekannt\"}");
  }

  c.flush();
  c.stop();
}

// ----------------------------------------------------------------- Ablauf

void setup() {
  // Erst den Ruhepegel schreiben, dann auf Ausgang stellen - sonst zucken die
  // Leuchten beim Booten einmal durch.
  for (uint8_t i = 0; i < ANZAHL; i++) {
    digitalWrite(LEUCHTEN[i].pin, LOW);
    pinMode(LEUCHTEN[i].pin, OUTPUT);
    digitalWrite(LEUCHTEN[i].pin, LOW);
    istAn[i] = false;
    manuell[i] = false;
  }

  Serial.begin(115200);
  startGrundLesen();
  matrix.begin();

#ifdef TEST_KALTSTART
  // Am Tisch den Kaltstart nachstellen: beim Einstecken faehrt auch der
  // WLAN-Koprozessor frisch hoch, bei /api/neustart nicht. Also hier neu
  // starten - der Sketch laeuft dann wie nach dem Einschalten der Steckdose
  // in einen Koprozessor, der selbst noch bootet.
  {
    std::string r;
    modem.begin();
    modem.timeout(1500);
    modem.write(std::string(PROMPT(_RESET)), r, "%s", CMD(_RESET));
    modem.timeout(MODEM_TIMEOUT);
    Serial.println("TEST: Koprozessor neu gestartet");
  }
#endif

  if (!taktgeberStarten()) Serial.println("Taktgeber laesst sich nicht starten");

  phase = PH_START;
  startSeit = millis();
  statusSeit = millis();
  schleifeBegann = millis();
  wechselAktiv = false;
}

// Kam die Saeule still hoch, weil die Zeit fehlte, holt sie die Vorfuehrung
// nach, sobald sie die Zeit doch bekommt - aber nur, wenn es dann wirklich
// nicht Nachtruhe ist und niemand inzwischen etwas gestellt hat. Ohne das
// blieb sie den ganzen Tag dunkel und auf "manuell": die Phase war durch,
// und die Zeit wurde nie wieder geholt.
static void nachholenPruefen() {
  if (!stillGestartet) return;
  if (!unberuehrt) { stillGestartet = false; return; }
  if (zeitStunde < 0) {
    if (millis() - zeitVersuch < 20000) return;
    zeitVersuch = millis();
    zeitHolen();
    if (zeitStunde < 0) {
      anmeldungZuletzt = 0;       // Anmeldung erzwingen, ihr Date-Kopf hilft
      return;
    }
  }
  stillGestartet = false;
  if (nachtruhe()) {
    // Es war doch Nacht. Dann nimmt die Saeule das Grundbild, das sie ohne
    // Uhrzeit gezeigt hat, sofort wieder zurueck.
    if (ohneNetzBild) {
      Serial.println("Zeit kam spaeter - es ist Nachtruhe, Grundbild geht aus");
      autoModus = false;
      for (uint8_t i = 0; i < STUFEN; i++) manuell[i] = false;
      manuellTaktAus();
    }
    ohneNetzBild = false;
    ohneNetzSeit = 0;
    return;
  }
  ohneNetzBild = false;
  ohneNetzSeit = 0;
  Serial.println("Zeit kam spaeter - Vorfuehrung wird nachgeholt");
  startSeit = millis();
  phase = PH_VORFUEHREN;
}

// Ohne Uhrzeit (also praktisch: ohne WLAN) soll die Saeule nicht aussehen wie
// ein Geraet ohne Strom. Erst zeigt die Matrix, dass sie lebt, dann kommt das
// gruene Grundbild dazu. Gestellt wird nichts mehr, sobald jemand selbst
// eingreift oder die Zeit doch kommt (nachholenPruefen).
static void ohneNetzPruefen() {
  if (zeitStunde >= 0 || !stillGestartet) return;
  if (!unberuehrt) { ohneNetzSeit = 0; return; }
  if (!ohneNetzSeit) ohneNetzSeit = millis();
  if (ohneNetzBild) return;
  if (millis() - ohneNetzSeit < KEIN_NETZ_BILD_MS) return;
  ohneNetzBild = true;
  autoModus = true;
  statusSetzen(RUHE, false);     // gruen, ohne Ansage
  Serial.println("Kein Netz, keine Uhrzeit - Grundbild gruen (Matrix zeigt den Punkt)");
}

// Niemand fragt mehr etwas? Dann ist die Verbindung nur noch auf dem Papier
// vorhanden. Der Koprozessor wird ganz abgeschaltet und neu angefangen - das
// ist das Einzige, was in diesem Zustand hilft.
// Verbunden, aber nach einer halben Minute noch keine Adresse? Dann ist die
// Verbindung nichts wert und wird neu gemacht - vorher stand die Saeule so
// bis in alle Ewigkeit.
//
// Und wenn das wiederholt nichts hilft, gibt der Router keine Adresse her.
// Am 22.11.2026 stand die Saeule genau so da: im WLAN angemeldet, aber ohne
// Adresse - die Matrix zeigte als letztes Glied eine 0, und im Netz war sie
// nicht zu finden. Nach dem dritten Fehlversuch nimmt sie darum die Adresse,
// die sie ohnehin immer hatte, und zwar fest. Lieber eine feste Adresse als
// gar keine: ohne Adresse ist eine Signalsaeule im Netz nicht vorhanden.
static const unsigned long ADRESSE_FRIST_MS = 30000;
static unsigned long verbundenOhneAdresse = 0;

static void adressePruefen() {
  if (WiFi.status() != WL_CONNECTED) { verbundenOhneAdresse = 0; return; }
  if (adresseDa()) { verbundenOhneAdresse = 0; dhcpFehl = 0; return; }
  if (!verbundenOhneAdresse) { verbundenOhneAdresse = millis(); return; }
  if (millis() - verbundenOhneAdresse < ADRESSE_FRIST_MS) return;
  verbundenOhneAdresse = 0;
  if (++dhcpFehl >= DHCP_VERSUCHE_BIS_FEST && !adresseFest) {
    adresseFest = true;
    Serial.print("Zum ");
    Serial.print(dhcpFehl);
    Serial.print(". Mal keine Adresse vom Router - nehme ");
    Serial.println(FEST_IP_TEXT);
    WiFi.config(IPAddress(FEST_IP), IPAddress(FEST_DNS),
                IPAddress(FEST_GATEWAY), IPAddress(FEST_MASKE));
  } else {
    Serial.println("Verbunden, aber keine Adresse - Verbindung wird neu gemacht");
  }
  wlanHartNeustart();            // kein WiFi.end() mehr (1.29.1)
  wlanVerbinden();
}

static void stillePruefen() {
  if (WiFi.status() != WL_CONNECTED) return;      // das macht wlanVerbinden
  if (!letzteAnfrage) { letzteAnfrage = millis(); return; }
  if (millis() - letzteAnfrage < STILLE_MS) return;
  if (stilleZuletzt && millis() - stilleZuletzt < STILLE_PAUSE_MS) return;
  stilleZuletzt = millis();
  if (!stilleSeit) stilleSeit = letzteAnfrage;
  stilleFolge++;
  Serial.print("Seit ");
  Serial.print((millis() - stilleSeit) / 1000);
  Serial.print(" s fragt niemand etwas - ");
  if (netzGeht() && millis() - stilleSeit < STILLE_LANG_MS) {
    Serial.println("das Netz geht aber: abwarten");
    stilleGeprueft++;
    return;
  }
  Serial.println("voller Neustart");
  stilleNeustarts++;
  stilleSeit = 0;
  wlanHartNeustart();
  letzteAnfrage = millis();      // der neuen Verbindung ihre Frist geben
  wlanVerbinden();
}

// Lebt die Saeule gerade ohne Netz? Das sagt die Matrix mit einem Punkt.
static bool ohneNetz() {
  return stillGestartet && zeitStunde < 0 && ohneNetzSeit
         && millis() - ohneNetzSeit >= KEIN_NETZ_MATRIX_MS;
}

void loop() {
  schleifeBegann = millis();
  wdScharf = true;          // ab dem ersten Durchlauf wird gewacht

  if (phase == PH_START) {
    // Erst gar nichts: ob vorgefuehrt wird, entscheidet die Uhrzeit, und die
    // gibt es erst mit dem WLAN. Bis dahin bleibt die Saeule dunkel - in der
    // falschen Richtung zu irren waere ein helles Zimmer um Viertel vor fuenf.
    phase = PH_WLAN;
    return;
  }

  if (phase == PH_WLAN) {
    // Alles aus, bevor irgendetwas anderes passiert.
    autoModus = false;
    manuellTaktAus();
    for (uint8_t i = 0; i < ANZAHL; i++) {
      manuell[i] = false;
      setzen(i, false);
    }
    warnAn = warnVomAlarm = warnVorAlarm = tonAn = false;
    tonTakt = 0;
    nothaltLedTakt = 0;
    piepSchritte = 0;
    piepIndex = 0;
    piepAn = false;
    statusSetzen(RUHE, false);   // Grundstellung ohne Ansage, aber dunkel
    matrix.beginDraw();
    matrix.clear();
    matrix.endDraw();

    // Das WLAN blockiert hier gut zehn Sekunden; der Zeitgeber laeuft weiter.
    wlanVerbinden();
    // Die Zeit kommt vom WLAN-Koprozessor nicht im selben Augenblick wie die
    // Verbindung. Ein einziger Versuch ging ins Leere, und weil eine
    // unbekannte Zeit als Nachtruhe gilt, blieb die Saeule den ganzen Tag
    // dunkel - am 20.11.2026 genau so passiert. Darum mehrere Versuche, und
    // wenn es dann noch nicht reicht, holt es sich die Anmeldung bei Home
    // Assistant aus deren Date-Kopf (siehe haSchritt).
    for (uint8_t v = 0; v < 6 && zeitStunde < 0; v++) {
      zeitHolen();
      if (zeitStunde < 0) warten(1500);
    }
    if (zeitStunde < 0) {
      haAnmelden();            // liefert die Zeit im Date-Kopf mit
      zeitVersuch = millis();
    }

    stillGestartet = zeitStunde < 0;
    if (stillGestartet) {
      // Keine Uhrzeit, weil kein Netz: nicht vorfuehren (es koennte Viertel
      // vor fuenf sein), aber auch nicht wie ein totes Geraet dastehen -
      // darum in Betrieb gehen und ohneNetzPruefen() uebernehmen lassen.
      ohneNetzSeit = millis();
      ohneNetzBild = false;
      matrixBild = 0xFF;
      phase = PH_BETRIEB;
      return;
    }
    if (nachtruhe()) {
      // Zwischen drei und sieben still: keine Vorfuehrung, keine Matrix,
      // Betriebsart manuell. So bleibt es, bis der Weckablauf etwas sagt.
      matrixBild = 0xFF;
      phase = PH_BETRIEB;
      return;
    }

    // Sonst die normale Vorfuehrung - die stellt die Schleife, nicht der
    // Zeitgeber, darum eine eigene Phase.
    startSeit = millis();
    phase = PH_VORFUEHREN;
    return;
  }

  if (phase == PH_VORFUEHREN) {
    startStellen();
    if (millis() - startSeit >= ST_ENDE) {
      for (uint8_t i = 0; i < ANZAHL; i++) setzen(i, false);
      // Startbild: das letzte Glied der Adresse, damit man sie am Geraet sieht
      // Eine 0 als letztes Glied heisst "keine Adresse" - das ist etwas
      // anderes als eine Adresse und soll auch anders aussehen (Max am
      // 22.11.2026: "er zeigt nun auf der LED-Matrix 0 danach 0 an").
      if (adresseDa()) matrixAdresse(WiFi.localIP()[3]);
      else             matrixZahl("--");
      matrixBild = 0xFF;        // danach wieder das Abbild der Saeule
      // Ausserhalb der Nachtruhe steht die Saeule danach auf Auto - der
      // Weckablauf und die Betriebsart finden sie so vor, wie man sie
      // erwartet. Von Hand laesst sich das jederzeit umstellen.
      autoModus = true;
      statusSetzen(RUHE, true);
      phase = PH_BETRIEB;
    }
    return;
  }

  if (WiFi.status() == WL_CONNECTED) {
    serverSicherstellen();        // kostet nichts, wenn er schon laeuft
    haAnmelden();                 // beim ersten Mal, danach einmal taeglich
    httpBedienen();
    ssePflegen();
    nachholenPruefen();           // still gestartet, weil die Zeit fehlte?
    adressePruefen();             // verbunden, aber ohne Adresse?
    stillePruefen();              // verbunden, aber spricht noch jemand?
  } else {
    static unsigned long letzterVersuch = 0;
    if (millis() - letzterVersuch > 20000) {
      letzterVersuch = millis();
      wlanVerbinden();
    }
  }
  ohneNetzPruefen();        // auch und gerade ohne Netz
  ramPruefen();             // und bevor der Platz ausgeht

  if (funkWunsch) {
    funkWunsch = false;
    funkMessenUndZurueck();
  }

  if (updateWunsch && millis() - updateAb > 500) updateFahren();

  // Eine halbe Sekunde Vorlauf, damit die Antwort das Haus verlaesst
  if (neustartWunsch && millis() - neustartAb > 500) {
    Serial.flush();
    NVIC_SystemReset();
  }

  if (diagLaeuft()) {
    diagnoseSchritt();
    matrixSpiegeln();
  } else {
    if (wechselAktiv && wechselZeit() >= wechselDauer() + RUHE_MS) wechselAktiv = false;
    takten();           // Alarmkopplung und Matrix; die Leuchten macht der Zeitgeber
  }

  // laengster Durchlauf seit der letzten Abfrage - zeigt, ob etwas bremst
  uint32_t dauer = millis() - schleifeBegann;
  if (dauer > schleifeMax) schleifeMax = (uint16_t)dauer;
}
