/*
  Schaltbox - Arduino UNO R4 WiFi
  ---------------------------------------------------------------------------
  Die Box mit Hauptschalter, Starttaster und Not-Aus, seit dem 6.12.2026 auf
  dem UNO R4 WiFi, der vorher die Signalsaeule gesteuert hat (Max). Der R4
  schaltet mit 5 V - damit ziehen die Module an den LEDs sicher durch, was
  am Pico W (3,3 V) nicht ging. Nach aussen dieselbe Schnittstelle wie die
  Fassungen fuer ESP32 und Pico in ../src/main.cpp ("typ":"box").

  Verdrahtung

  (Max' Belegung, 6.12.2026; die beiden LEDs am 7.12. getauscht)

    D9/D10/D8  RGB-LED im Not-Aus (Rot/Gruen/Blau), gemeinsame Anode an 5 V: LOW = an.
               Seit 1.13.0 (Max am 16.12.2026) statt der einfachen LED an D1 - D1 ist frei.
               Farbe: &farbe=rot|gruen|blau|gelb|magenta|cyan|weiss an /api/led/nothalt und /api/led/alle;
               ohne Angabe bleibt die letzte (nach dem Start Blau). Nur an/aus je Farbe, kein Dimmen
               (gestellt wird im Zeitgeber; D8 koennte am R4 ohnehin kein PWM).
    D2   Starttaster          Eingang, Schliesser nach GND
    D3   Hauptschalter        Eingang, Schliesser nach GND
    D4   Not-Aus              Eingang, Schliesser nach GND
    D7   LED im Starttaster   Ausgang, HIGH (5 V) = an
    A4   SDA  Kopplung zum runden Display (ESP32, GPIO 21), seit 1.10.0
    A5   SCL  Kopplung zum runden Display (ESP32, GPIO 22)
         Je 2 kOhm von A4 und A5 an 3V3 (Max, 15.12.2026). Die Box ist dort I2C-Slave (Adresse 0x42)
         und zieht die Leitungen nur nach Masse - 5 V duerfen nie darauf, der ESP vertraegt 3,3 V.

  Die Eingaenge haben den internen Pull-up: offen = HIGH = aus, geschlossen =
  LOW = an, entprellt ueber ENTPRELL_MS. Eingaenge und LEDs sind getrennt:
  kein Eingang schaltet von selbst eine LED, das macht Home Assistant.

  Die Matrix ist seit 1.7.0 von selbst dunkel. Home Assistant bestellt, was
  sie zeigt: nichts, einen Text, ein freies Bild oder die drei Eingaenge als
  Balken (links Hauptschalter, Mitte Starttaster, rechts Not-Aus, unten links
  ein Punkt ohne WLAN - das Bild bis 1.6.0).

  Gelesen und geschaltet wird im Zeitgeber, hundert Mal je Sekunde - beim R4
  haelt jede Anfrage aus dem Netz die Schleife leicht 200 ms auf, und ein
  Blinktakt oder ein kurzer Tastendruck darf daran nicht haengen.

  HTTP (Port 80)
    GET  /                    kleine Seite
    GET  /api/state           Zustand als JSON, "typ":"box"
    GET  /api/ping            {"ok":true,"typ":"box"}
    GET  :8081/api/events     Ereignisstrom (SSE), bei jeder Aenderung
    POST /api/led/<start|nothalt>?an=1|0[&blinken=<ms>]
    POST /api/led/alle?an=1|0[&blinken=<ms>]   beide LEDs in einem Zug, im
                              selben Takt und im Gleichschritt (seit 1.5.4)
    Seit 1.6.0 dazu bei beiden: &dauer=<ms> - die LED geht danach von selbst
    aus (ein Blitz, eine Animation von drei Sekunden), und bei "alle"
    &wechsel=1 - die LEDs blinken im Wechsel statt zusammen. Beides laeuft im
    Geraet: eine Animation, die Home Assistant mit Einzelbefehlen taktete,
    waere ein Zufallstakt.
    POST /api/matrix?modus=aus|eingaenge        (seit 1.7.0)
    POST /api/matrix?text=<Text>[&tempo=<ms je Spalte>]   bis zwei Zeichen
                              stehen, laengere laufen durch
    POST /api/matrix?punkte=<24 Hex-Zeichen>    acht Zeilen zu zwoelf Punkten,
                              je Zeile drei Hex-Zeichen, hoechstes Bit links
                              (bei allen: &dauer=<ms>, danach wieder dunkel)
    POST /api/kopplung?an=1|0 Kopplung zum Display ein/aus. Seit 1.11.0 schaltet die Box sie
                              30 s nach dem ersten WLAN von selbst ein (ohne WLAN nach 150 s);
                              an=0 sperrt sie bis zum naechsten Start - so bleibt die Box per Funk
                              zu retten, falls sie sich an der Kopplung einmal aufhaengt.
    POST /api/anmelden        sich sofort bei Home Assistant anmelden
    POST /api/neustart        neu starten (Antwort zuerst)
    POST /api/update?url=http://...   Update ueber Funk (seit 1.5.2): der
                              WLAN-Prozessor laedt eine .ota-Datei, prueft sie
                              und spielt sie auf. Werkzeug:
                              ../../signalsaeule/funkupdate.py --schaltbox

  Zugangsdaten: arduino_secrets.h (wie bei der Saeule, nicht im Repo).
  Die Netzteile dieses Sketches (WLAN-Aufbau, Server, Anmeldung, Wachhund)
  stammen aus dem Saeulen-Sketch - die Gruende fuer jede Vorkehrung stehen
  dort und in CLAUDE.md.
*/

#include "ArduinoGraphics.h"
#include "Arduino_LED_Matrix.h"
#include <WiFiS3.h>
#include <EEPROM.h>
#include "FspTimer.h"
#include <OTAUpdate.h>
#include "arduino_secrets.h"
#include <Wire.h>

#ifdef TEST_TISCH
static const char* VERSION  = "1.11.0-tisch";
#else
static const char* VERSION  = "1.20.0";
#endif
static const char* BOARD    = "Arduino UNO R4 WiFi";
#ifdef TEST_TISCH
static const char* HOSTNAME = "schaltbox-tisch";
#else
static const char* HOSTNAME = "schaltbox";
#endif
static const uint16_t SSE_PORT = 8081;
static const uint32_t ENTPRELL_MS = 30;
static const uint16_t TAKT_MIN_MS = 100;
static const uint16_t TAKT_MAX_MS = 60000;

// Alle Typen vor der ersten Funktion (arduino-cli setzt seine Prototypen davor)
struct Eingang {
  const char* key;
  const char* name;
  uint8_t pin;
  volatile bool an;          // entprellt: Kontakt geschlossen
  volatile bool roh;
  volatile uint32_t rohSeit;
  volatile uint32_t seit;    // millis() der letzten Aenderung
  volatile uint32_t zaehler; // wie oft "an" seit dem Start
};

struct Leuchte {
  const char* key;
  const char* name;
  uint8_t pin;
  volatile bool an;          // gewuenscht (logisch)
  volatile uint16_t takt;    // Periode in ms, 0 = dauerhaft
  volatile uint32_t ab;      // ab wann der Takt zaehlt
  volatile bool live;        // was gerade am Pin steht
  volatile uint16_t versatz; // Verschiebung im Takt (halbe Periode = im Wechsel)
  volatile uint32_t bis;     // geht dann von selbst aus (millis), 0 = bleibt
  volatile bool befristet;   // "bis" gilt
};

static Eingang EINGAENGE[] = {
  {"hauptschalter", "Hauptschalter", 3, false, false, 0, 0, 0},
  {"start",         "Starttaster",   2, false, false, 0, 0, 0},
  {"nothalt",       "Not-Aus",       4, false, false, 0, 0, 0},
};
static const uint8_t EINGANG_ANZAHL = sizeof(EINGAENGE) / sizeof(EINGAENGE[0]);

static Leuchte LEUCHTEN[] = {
  {"start",   "LED Starttaster", 6, false, 0, 0, false},   // RGB seit 1.18.0: der Pin hier ist Rot, siehe RGB_PINS
  {"nothalt", "LED Not-Aus",     9, false, 0, 0, false},   // RGB: der Pin hier ist Rot, siehe RGB_PINS
};
static const uint8_t LEUCHTEN_ANZAHL = sizeof(LEUCHTEN) / sizeof(LEUCHTEN[0]);

// Die LED im Not-Aus ist eine RGB-LED mit gemeinsamer Anode (LOW = an) an D9 (Rot), D10 (Gruen), D8 (Blau).
// Seit 1.16.0 (Max am 16.12.2026: "sie kann dimmen, Farbverlaeufe, etc") mischt die Box jede Farbe: ein
// eigener Zeitgeber taktet die drei Pins (Software-PWM, 100 Stufen bei 100 Hz - D8 hat am R4 kein PWM).
//   &farbe=<Name>|<rrggbb>   rot orange gelb gruen tuerkis cyan blau violett pink magenta weiss warmweiss,
//                            dazu bunt (kraeftige Farben der Reihe nach, eine je Blinktakt) und regenbogen
//   &hell=<1..100>           Helligkeit
//   &effekt=fest|atmen|verlauf|saege   atmen: schwillt an und ab; verlauf: gleitet zwischen farbe und &farbe2=;
//                            saege: schwillt an und faellt hart auf aus, abwechselnd in farbe und &farbe2=
//   &periode=<ms>            Dauer eines Durchgangs von atmen, verlauf und regenbogen
// Ein Befehl mit &farbe= ohne &effekt= steht fest. Blinken (&blinken=) geht mit allem zusammen.
static const uint8_t IDX_RGB = 1;
// Zwei RGB-LEDs, beide leuchten bei LOW (gemeinsames Bein an Plus). Index wie LEUCHTEN: 0 = Starttaster
// (seit 1.18.0, Max am 17.12.2026: Rot D6 ueber 220 Ohm, Gruen D5 und Blau D13 ueber je 100 Ohm; gruene Kappe -
// Gruen, Tuerkis, Pink, Blau und Rot kommen gut, Gelb und Orange sehen aus wie Gruen), 1 = Not-Aus (D9/D10/D8).
static const uint8_t RGB_PINS[2][3] = {{6, 5, 13}, {9, 10, 8}};
enum : uint8_t { E_FEST, E_ATMEN, E_VERLAUF, E_REGENBOGEN, E_BUNT, E_SAEGE };
static const char* const EFFEKTE[6] = {"fest", "atmen", "verlauf", "regenbogen", "bunt", "saege"};
struct RgbBild { uint8_t c1[3]; uint8_t c2[3]; uint8_t effekt; uint16_t periode; uint8_t hell; char name[12]; };
static const RgbBild RGB_PINK = {{255, 0, 140}, {0, 0, 0}, E_FEST, 3000, 100, "pink"};
static const RgbBild RGB_BLAU = {{0, 0, 255}, {0, 0, 0}, E_FEST, 3000, 100, "blau"};
static const RgbBild RGB_GRUEN = {{0, 255, 0}, {0, 0, 0}, E_FEST, 3000, 100, "gruen"};
static const RgbBild RGB_ROT = {{255, 0, 0}, {0, 0, 0}, E_FEST, 3000, 100, "rot"};
static RgbBild rgbs[2] = {RGB_ROT, RGB_PINK};      // gilt jetzt (geschrieben nur bei gesperrten Unterbrechungen)
static RgbBild& rgb = rgbs[1];                     // die im Not-Aus
static RgbBild rgbWunsch[2];                       // im Anlauf bestellt, gilt ab der Freigabe
static bool rgbWunschDa[2] = {false, false};
static const RgbBild& rgbOhneWunsch(uint8_t i) { return i ? RGB_BLAU : RGB_GRUEN; }
static const uint8_t PWM_STUFEN = 100;
static volatile uint8_t pwmStufe[2][3] = {{0, 0, 0}, {0, 0, 0}};   // 0 = aus ... PWM_STUFEN = voll an
static const uint8_t BUNT[6] = {0b001, 0b010, 0b100, 0b011, 0b101, 0b110};
struct FarbName { const char* name; uint8_t c[3]; };
static const FarbName FARBEN[] = {
  {"rot", {255, 0, 0}}, {"orange", {255, 70, 0}}, {"gelb", {255, 170, 0}}, {"gruen", {0, 255, 0}},
  {"tuerkis", {0, 255, 110}}, {"cyan", {0, 255, 255}}, {"blau", {0, 0, 255}}, {"violett", {130, 0, 255}},
  {"pink", {255, 0, 140}}, {"magenta", {255, 0, 255}}, {"weiss", {255, 255, 255}}, {"warmweiss", {255, 150, 45}},
};

// Der schnelle Zeitgeber (10 kHz): taktet die drei Pins. Nur digitalWrite.
static void pwmISR(timer_callback_args_t*) {
  static uint8_t z = 0, steht[2][3] = {{0, 0, 0}, {0, 0, 0}};
  if (z == 0) {
    for (uint8_t i = 0; i < 2; i++)
      for (uint8_t k = 0; k < 3; k++) { steht[i][k] = pwmStufe[i][k]; digitalWrite(RGB_PINS[i][k], steht[i][k] ? LOW : HIGH); }
  } else {
    for (uint8_t i = 0; i < 2; i++)
      for (uint8_t k = 0; k < 3; k++) if (z == steht[i][k]) digitalWrite(RGB_PINS[i][k], HIGH);
  }
  if (++z >= PWM_STUFEN) z = 0;
}

// Laeuft im 100-Hz-Zeitgeber: was die RGB-LED in diesem Augenblick zeigt.
static void rgbRechnen(uint8_t led, bool soll, uint32_t jetzt, uint32_t ab, uint16_t takt, uint16_t versatz) {
  const RgbBild& rgb = rgbs[led];
  uint8_t c[3] = {0, 0, 0};
  if (soll) {
    const uint32_t per = rgb.periode >= 200 ? rgb.periode : 3000;
    const uint32_t t = (jetzt - ab) % per;
    uint32_t tri = t * 510u / per;                 // 0..255..0
    if (tri > 255) tri = 510 - tri;
    switch (rgb.effekt) {
      case E_ATMEN:
        for (uint8_t k = 0; k < 3; k++) c[k] = (uint8_t)((uint32_t)rgb.c1[k] * (25u + tri * 230u / 255u) / 255u);
        break;
      case E_VERLAUF:
        for (uint8_t k = 0; k < 3; k++) c[k] = (uint8_t)((int)rgb.c1[k] + ((int)rgb.c2[k] - (int)rgb.c1[k]) * (int)tri / 255);
        break;
      case E_REGENBOGEN: {
        const uint16_t h = (uint16_t)(t * 1530u / per);        // sechs Abschnitte zu je 255
        const uint8_t a = h / 255, f = h % 255;
        const uint8_t tab[6][3] = {{255, f, 0}, {(uint8_t)(255 - f), 255, 0}, {0, 255, f}, {0, (uint8_t)(255 - f), 255}, {f, 0, 255}, {255, 0, (uint8_t)(255 - f)}};
        for (uint8_t k = 0; k < 3; k++) c[k] = tab[a % 6][k];
        break;
      }
      case E_SAEGE: {
        // Seit 1.20.0 (Max am 30.12.2026, "ich bin nicht da"): von aus weich bis voll, dann hart zurueck auf aus;
        // ein Durchgang in farbe, der naechste in farbe2.
        const uint8_t* f = ((jetzt - ab) % (2 * per)) < per ? rgb.c1 : rgb.c2;
        const uint32_t r = t * 255u / per;
        for (uint8_t k = 0; k < 3; k++) c[k] = (uint8_t)((uint32_t)f[k] * r / 255u);
        break;
      }
      case E_BUNT: {
        const uint8_t m = BUNT[((jetzt - ab + versatz) / (takt ? takt : 600)) % 6];
        for (uint8_t k = 0; k < 3; k++) c[k] = (m >> k) & 1 ? 255 : 0;
        break;
      }
      default:
        for (uint8_t k = 0; k < 3; k++) c[k] = rgb.c1[k];
    }
  }
  // Bis 1.17.0 wurde Farbe mal Helligkeit quadriert und jeder Kanal auf mindestens eine Stufe gehoben: bei 15 %
  // (nachts) blieben nur zwei Stufen, Orange wurde Gelb, der Verlauf Weiss und Pink (Max am 16.12.2026: "die vom
  // Not-Aus sagt weiss ... kurz gelb"). Jetzt: die Farbe quadratisch (das Auge), die Helligkeit gerade dazu -
  // das Mischverhaeltnis bleibt beim Dimmen gleich. Nur der hellste Kanal wird auf eine Stufe gehoben.
  uint8_t hellster = 0, stufen[3];
  for (uint8_t k = 0; k < 3; k++) {
    const uint32_t v = c[k];
    stufen[k] = (uint8_t)((v * v * PWM_STUFEN / 65025u * rgb.hell + 50u) / 100u);
    if (c[k] > c[hellster]) hellster = k;
  }
  if (c[hellster] && rgb.hell && !stufen[hellster]) stufen[hellster] = 1;
  for (uint8_t k = 0; k < 3; k++) pwmStufe[led][k] = stufen[k];
}

static int8_t hexZiffer(char z) {
  if (z >= '0' && z <= '9') return z - '0';
  if (z >= 'a' && z <= 'f') return z - 'a' + 10;
  if (z >= 'A' && z <= 'F') return z - 'A' + 10;
  return -1;
}
// Name oder rrggbb -> Farbe; false = kenne ich nicht
static bool farbeLesen(const String& name, uint8_t c[3]) {
  for (const FarbName& f : FARBEN) if (name == f.name) { memcpy(c, f.c, 3); return true; }
  if (name.length() != 6) return false;
  for (uint8_t k = 0; k < 3; k++) {
    const int8_t h = hexZiffer(name[2 * k]), l = hexZiffer(name[2 * k + 1]);
    if (h < 0 || l < 0) return false;
    c[k] = (uint8_t)(h * 16 + l);
  }
  return true;
}
// Liest farbe, farbe2, effekt, hell, periode aus einem Befehl in ein Bild (was fehlt, bleibt)
static void rgbLesen(RgbBild& b, const String& farbe, const String& farbe2, const String& effekt, long hell, long periode) {
  if (farbe == "bunt") { b.effekt = E_BUNT; strcpy(b.name, "bunt"); }
  else if (farbe == "regenbogen") { b.effekt = E_REGENBOGEN; strcpy(b.name, "regenbogen"); }
  else if (farbe.length() && farbeLesen(farbe, b.c1)) {
    b.effekt = E_FEST;
    strncpy(b.name, farbe.c_str(), sizeof(b.name) - 1); b.name[sizeof(b.name) - 1] = 0;
  }
  if (farbe2.length()) farbeLesen(farbe2, b.c2);
  if (effekt == "atmen") b.effekt = E_ATMEN;
  else if (effekt == "verlauf") b.effekt = E_VERLAUF;
  else if (effekt == "saege") b.effekt = E_SAEGE;
  else if (effekt == "fest" && b.effekt != E_BUNT && b.effekt != E_REGENBOGEN) b.effekt = E_FEST;
  if (hell >= 1 && hell <= 100) b.hell = (uint8_t)hell;
  if (periode >= 200 && periode <= 60000) b.periode = (uint16_t)periode;
}
static void rgbSetzen(uint8_t led, const RgbBild& b) {
  noInterrupts();
  rgbs[led] = b;
  interrupts();
}
// Nacht (seit 1.15.0): sagt Home Assistant mit &nacht=1|0 an jedem LED-Befehl. Steht im EEPROM, damit die Box
// es schon beim Einschalten weiss - nachts bleibt der Anlauf dunkel, am Tag leuchtet er pink.
static bool nachtRuhe = false;
static void nachtLesen(const String& wert) {
  if (!wert.length()) return;
  const bool n = wert == "1";
  if (n == nachtRuhe) return;
  nachtRuhe = n;
  EEPROM.update(0, n ? 1 : 0);
}

// ------------------------------------------------------------------ Anlauf
//
// Seit 1.9.0 (Max, 11.12.2026): nach jedem Einschalten ist die Box erst einmal zu. Im Geraet, nicht in
// Home Assistant:
//   1. Strom da: kein Tastendruck zaehlt, kein Ereignis geht hinaus. Die LEDs bleiben DUNKEL (seit 1.14.0,
//      Max am 16.12.2026: die Box startete nachts mehrmals neu und machte jedes Mal beide Taster-LEDs an).
//      Bis 1.13.0 leuchteten beide, bis die Box freigab. Seit 1.15.0 am Tag pink, siehe anlaufBild.
//      /api/state nennt die Phase; Home Assistant zeigt die Eingaenge so lange als "nicht verfuegbar"
//      (Integration ab 2.32.0) und uebernimmt bei der Freigabe ihre Stellung, ohne etwas zu schalten.
//   2. WLAN steht: die Box fragt Home Assistant, ob das runde Display da ist und wie es JETZT steht:
//      Lichtautomatik, Licht, Arbeitsplatz (Schreibtisch-Dose), Not-Aus-Sperre. Nicht der Stand von
//      vor dem Ausschalten zaehlt - in der Zwischenzeit kann sich alles geaendert haben.
//   3. Beide da: passen die Schalter zu dem, was in Home Assistant gilt? Der Not-Aus muss heraus sein;
//      der Hauptschalter muss auf Ein stehen, wenn der Arbeitsplatz an ist, sonst auf Aus (nach einem
//      Not-Aus immer auf Aus). Wenn nicht, nennt die Box, was zu tun ist ("Hauptschalter auf Aus
//      stellen", "Not-Aus herausziehen") - das Display zeigt es - und bleibt zu, bis es stimmt.
//   4. Freigabe: blaue LED (Not-Aus) an, wenn die Lichtautomatik laeuft; gruene LED (Start) an, wenn
//      das Licht brennt. Hat Home Assistant waehrend des Anlaufs schon selbst LED-Befehle geschickt,
//      gelten die. Ab jetzt wird jeder Eingang sofort gemeldet.
// Fehlt das Display laenger als ANLAUF_OHNE_ANZEIGE_MS, gibt die Box trotzdem frei (sonst waere sie
// mit einem kaputten Display unbrauchbar). POST /api/anlauf?frei=1 gibt von Hand frei.
enum AnlaufPhase : uint8_t { A_START, A_NETZ, A_SCHALTER, A_FREI };
static const char* const ANLAUF_NAMEN[] = {"start", "netz", "schalter", "frei"};
static volatile uint8_t anlaufPhase = A_START;
static volatile bool anlaufGeaendert = false;       // ein Eingang hat sich waehrend des Anlaufs bewegt
static char anlaufHinweis[40] = "";
static char anlaufGrund[56] = "";                    // wodurch zuletzt freigegeben wurde (steht in /api/state)
static bool anlaufHaDa = false, anlaufAnzeigeDa = false, anlaufOhneAnzeige = false;
static bool anlaufAutomatik = false, anlaufLicht = false;
static uint8_t anlaufArbeitsplatz = 2;               // in Home Assistant: 1 an, 0 aus, 2 unbekannt (dann gilt jede Stellung)
static bool anlaufSperre = false;                    // in Home Assistant gilt die Not-Aus-Sperre
static uint32_t anlaufGefragt = 0, anlaufNetzSeit = 0, anlaufStimmtSeit = 0;
static bool anlaufKabel = false;                     // der Stand fuer den Anlauf kam zuletzt ueber die Adern vom Display
static bool anlaufNurKabel = false;                  // zum Pruefen (POST /api/anlauf?neu=1&kabel=1): dieser Anlauf fragt nicht ueber WLAN
static const uint32_t ANLAUF_FRAGE_MS = 3000;        // so oft wird Home Assistant im Anlauf gefragt (danach nie mehr)
static const uint32_t ANLAUF_OHNE_ANZEIGE_MS = 120000;
static const uint32_t ANLAUF_RUHE_MS = 500;          // so lange muessen die Schalter stimmen
// LED-Befehle, die waehrend des Anlaufs kamen: sie gelten ab der Freigabe
struct LedWunsch { bool da; bool an; long takt; long dauer; uint16_t versatz; };
static LedWunsch ledWunsch[2] = {{false, false, 0, 0, 0}, {false, false, 0, 0, 0}};
// Was Home Assistant gefragt wird: "<Display da> <Lichtautomatik an> <Licht an> <Arbeitsplatz> <Not-Aus-Sperre>",
// je 0 oder 1; der Arbeitsplatz 2, wenn seine Dose gerade nicht zu erreichen ist.
// Das Display meldet sich dort alle 30 s als sensor.rundanzeige.
static const char ANLAUF_VORLAGE[] =
  "{\"template\":\"{% set a = states.sensor.rundanzeige %}"
  "{{ (a is not none and (now() - a.last_updated).total_seconds() < 100) | int }} "
  "{{ is_state('switch.adaptives_licht_dimme_max_automatik', 'on') | int }} "
  "{{ is_state('light.dimme_max', 'on') | int }} "
  "{% set d = states('switch.og_zimmer_max_plug_schreibtisch') %}"
  "{{ 1 if d == 'on' else (0 if d == 'off' else 2) }} "
  "{{ is_state('input_boolean.ki_schaltbox_not_aus_ausgelost', 'on') | int }}\"}";
#ifdef TEST_TISCH
// Am Tisch (zweites Board ohne Schalter): die Eingaenge kommen aus /api/test, kein Pin wird angefasst
static volatile bool testEingang[3] = {false, false, false};
static int8_t testArbeitsplatz = -1, testSperre = -1;   // -1: was Home Assistant sagt
#endif

ArduinoLEDMatrix matrix;
WiFiServer server(80);
WiFiServer sseServer(SSE_PORT);

static volatile bool geaendert = false;     // ein Eingang hat gewechselt
static uint32_t schleifeBegann = 0;

// ------------------------------------------------------------ Startgrund

static char startGrund[48] = "unbekannt";

static void startGrundLesen() {
  const uint8_t r0 = R_SYSTEM->RSTSR0;
  const uint16_t r1 = R_SYSTEM->RSTSR1;
  const char* t = "Taster oder unbekannt";
  if (r0 & 0x01) t = "Strom";
  else if (r0 & 0x0E) t = "Unterspannung";
  else if (r1 & 0x04) t = "Software";
  else if (r1 & 0x03) t = "Watchdog";
  strncpy(startGrund, t, sizeof(startGrund) - 1);
  if (r0) R_SYSTEM->RSTSR0 = 0;       // sonst erbt der naechste Start die Flags
  if (r1) R_SYSTEM->RSTSR1 = 0;
  Serial.print("Start: ");
  Serial.println(startGrund);
}

// ------------------------------------------------------- Update ueber Funk
//
// Wie bei der Saeule (dort stehen die Gruende): Antwort zuerst, Arbeit danach;
// waehrend des Ladens ist der Wachhund aus und beide LEDs sind aus. Scheitert
// ein Schritt, laeuft die alte Fassung weiter, und Schritt und Zahl stehen in
// /api/state unter "update".
static OTAUpdate ota;
static const char UPDATE_DATEI[] = "/update.bin";
static char updateUrl[161] = "";
static bool updateWunsch = false;
static uint32_t updateAb = 0;
static const char* updateStand = "bereit";   // bereit, laeuft, fehler
static const char* updateSchritt = "";
static int updateCode = 0;

// ------------------------------------------------- Zeitgeber: lesen und stellen

static const uint32_t WD_FRIST_MS = 45000;
static volatile bool wdScharf = false;
static void wdFrisch() { schleifeBegann = millis(); }

// Jede Frage an den WLAN-Baustein (Status, Adresse, Signal, "ist da ein Klient?") dauert einige
// zehn Millisekunden. Bis 1.7.1 stellte die Hauptschleife rund neun solche Fragen je Durchlauf und
// brauchte dafuer etwa 0,3 s - so lange lag ein Tastendruck oder das Loslassen herum, bevor Home
// Assistant davon erfuhr (beim Dimmen lief das Licht nach dem Loslassen noch weiter). Jetzt wird
// der Zustand kurz gemerkt, und die Schleife schaut in jedem Durchlauf zuerst nach den Tastern.
static bool wlanGemerkt = false;
static uint32_t wlanGeprueft = 0;
static bool wlanDa() {
  if (!wlanGeprueft || (uint32_t)(millis() - wlanGeprueft) > 500) {
    wlanGemerkt = WiFi.status() == WL_CONNECTED;
    wlanGeprueft = millis() ? millis() : 1;
  }
  return wlanGemerkt;
}
static void wlanVergessen() { wlanGeprueft = 0; }

// Dauer der Hauptschleife, je Fenster von fuenf Sekunden (steht in /api/state)
static uint16_t schleifeMittelMs = 0, schleifeMaxMs = 0;
static void schleifeMessen(uint32_t dauer) {
  static uint32_t fensterAb = 0, summe = 0, anzahl = 0, hoechste = 0;
  summe += dauer;
  anzahl++;
  if (dauer > hoechste) hoechste = dauer;
  if ((uint32_t)(millis() - fensterAb) >= 5000) {
    schleifeMittelMs = (uint16_t)(summe / anzahl);
    schleifeMaxMs = (uint16_t)(hoechste > 65535 ? 65535 : hoechste);
    fensterAb = millis();
    summe = anzahl = hoechste = 0;
  }
}

static bool imTakt(uint16_t takt, uint32_t ab, uint16_t versatz) {
  if (!takt) return true;
  return ((millis() - ab + versatz) % takt) < (takt / 2u);
}

FspTimer taktgeber;

static void taktISR(timer_callback_args_t*) {
  // Haengt die Hauptschleife, startet das Geraet neu (wie die Saeule)
  if (wdScharf && (uint32_t)(millis() - schleifeBegann) > WD_FRIST_MS) {
    wdScharf = false;
    NVIC_SystemReset();
  }
  const uint32_t jetzt = millis();
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++) {
    Eingang& e = EINGAENGE[i];
#ifdef TEST_TISCH
    const bool roh = testEingang[i];
#else
    const bool roh = digitalRead(e.pin) == LOW;       // Schliesser nach GND
#endif
    if (roh != e.roh) {
      e.roh = roh;
      e.rohSeit = jetzt;
    } else if (roh != e.an && jetzt - e.rohSeit >= ENTPRELL_MS) {
      e.an = roh;
      e.seit = jetzt;
      if (anlaufPhase == A_FREI) {
        if (roh) e.zaehler = e.zaehler + 1;
        geaendert = true;
      } else anlaufGeaendert = true;                  // im Anlauf: kein Ereignis, kein Zaehler
    }
  }
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    Leuchte& l = LEUCHTEN[i];
    if (l.an && l.befristet && (int32_t)(jetzt - l.bis) >= 0) {
      l.an = false;                    // die Frist ist um: von selbst aus
      l.takt = 0;
      l.befristet = false;
      geaendert = true;
    }
    const bool soll = l.an && imTakt(l.takt, l.ab, l.versatz);
    l.live = soll;
#ifndef TEST_TISCH
    rgbRechnen(i, soll, jetzt, l.ab, l.takt, l.versatz);
#endif
  }
}

FspTimer pwmgeber;
static bool pwmLaeuft = false;
static bool zeitgeberHolen(FspTimer& t, float hz, void (*isr)(timer_callback_args_t*)) {
  uint8_t typ;
  int8_t kanal = FspTimer::get_available_timer(typ);
  if (kanal < 0) {
    FspTimer::force_use_of_pwm_reserved_timer();
    kanal = FspTimer::get_available_timer(typ, true);
  }
  if (kanal < 0) return false;
  if (!t.begin(TIMER_MODE_PERIODIC, typ, (uint8_t)kanal, hz, 0.0f, isr, nullptr)) return false;
  if (!t.setup_overflow_irq()) return false;
  if (!t.open()) return false;
  return t.start();
}

static bool taktgeberStarten() {
  if (!zeitgeberHolen(taktgeber, 100.0f, taktISR)) return false;
#ifndef TEST_TISCH
  pwmLaeuft = zeitgeberHolen(pwmgeber, 100.0f * PWM_STUFEN, pwmISR);
  if (!pwmLaeuft) Serial.println("RGB: kein Zeitgeber frei - die LED bleibt, wie sie steht");
#endif
  return true;
}

// ------------------------------------------------------------------ Matrix

// Seit 1.7.0 ist die Matrix von selbst dunkel und zeigt nur, was Home
// Assistant bestellt (Max am 7.12.2026: die Box macht nichts von selbst, sie
// meldet nur, gesteuert wird aus Home Assistant):
//   aus        dunkel (so startet die Box, gemerkt wird nichts)
//   eingaenge  die drei Eingaenge als Balken (das Bild bis 1.6.0)
//   text       ein Text; bis zwei Zeichen steht er, laengere laufen durch
//   punkte     ein freies Bild, acht Zeilen zu zwoelf Punkten
// Gezeichnet wird in loop(), nicht im Zeitgeber.
enum MatrixModus : uint8_t { M_AUS, M_EINGAENGE, M_TEXT, M_PUNKTE };
static const char* const MATRIX_NAMEN[] = {"aus", "eingaenge", "text", "punkte"};
static const uint16_t MATRIX_TEMPO_MIN_MS = 30;
static const uint16_t MATRIX_TEMPO_MAX_MS = 1000;
static MatrixModus matrixModus = M_AUS;
static char     matrixText[64] = "";
static uint16_t matrixPunkte[8] = {0};       // je Zeile zwoelf Bit, Bit 11 = links
static uint16_t matrixTempo = 90;            // ms je Spalte beim Laufen
static bool     matrixBefristet = false;
static uint32_t matrixBis = 0;
static bool     matrixNeu = true;            // neu zeichnen
static int16_t  matrixX = 12;
static uint32_t matrixSchritt = 0;

// (uint8_t statt MatrixModus: arduino-cli setzt seine Prototypen vor das enum)
static void matrixStellen(uint8_t m, long dauer) {
  matrixModus = (MatrixModus)m;
  matrixBefristet = dauer > 0;
  matrixBis = millis() + (uint32_t)dauer;
  matrixNeu = true;
  matrixX = 12;
  matrixSchritt = millis();
  geaendert = true;
}

static void matrixTextZeichnen(int x) {
  matrix.beginDraw();
  matrix.clear();
  matrix.stroke(0xFFFFFFFF);
  matrix.textFont(Font_5x7);
  matrix.text(matrixText, x, 1);
  matrix.endDraw();
}

static void matrixZeigen() {
  if (matrixBefristet && (int32_t)(millis() - matrixBis) >= 0) matrixStellen(M_AUS, 0);
  switch (matrixModus) {
    case M_AUS:
      if (matrixNeu) { matrix.beginDraw(); matrix.clear(); matrix.endDraw(); }
      break;
    case M_EINGAENGE: {
      static uint8_t zuletzt = 0xFF;
      uint8_t sig = 0;
      for (uint8_t i = 0; i < EINGANG_ANZAHL; i++) if (EINGAENGE[i].an) sig |= (uint8_t)(1 << i);
      if (!wlanDa()) sig |= 0x80;
      if (!matrixNeu && sig == zuletzt) break;
      zuletzt = sig;
      matrix.beginDraw();
      matrix.clear();
      matrix.noStroke();
      matrix.fill(0xFFFFFF);
      for (uint8_t i = 0; i < EINGANG_ANZAHL; i++)
        if (sig & (1 << i)) matrix.rect(1 + i * 4, 1, 2, 5);
      if (sig & 0x80) matrix.rect(0, 7, 1, 1);          // kein WLAN
      matrix.endDraw();
      break;
    }
    case M_PUNKTE:
      if (matrixNeu) {
        matrix.beginDraw();
        matrix.clear();
        matrix.stroke(0xFFFFFFFF);
        for (uint8_t y = 0; y < 8; y++)
          for (uint8_t x = 0; x < 12; x++)
            if (matrixPunkte[y] & (uint16_t)(1 << (11 - x))) matrix.point(x, y);
        matrix.endDraw();
      }
      break;
    case M_TEXT: {
      const int breite = (int)strlen(matrixText) * 5;   // Font_5x7: fuenf Punkte je Zeichen
      if (breite <= 12) {
        if (matrixNeu) matrixTextZeichnen((12 - breite) / 2);
      } else if (matrixNeu || millis() - matrixSchritt >= matrixTempo) {
        matrixTextZeichnen(matrixX);
        if (--matrixX < -breite) matrixX = 12;
        matrixSchritt = millis();
      }
      break;
    }
  }
  matrixNeu = false;
}

// -------------------------------------------------------------------- WLAN

static const unsigned long STILLE_MS = 180000;
static const unsigned long STILLE_PAUSE_MS = 300000;
static unsigned long letzteAnfrage = 0;
static unsigned long stilleZuletzt = 0;
static uint16_t stilleNeustarts = 0;
// Hilft das Neuverbinden nicht, startet die Box ganz neu - fruehestens nach dieser Laufzeit,
// damit sie bei abgeschaltetem Home Assistant nicht alle paar Minuten neu startet.
static const unsigned long STILLE_NEUSTART_AB_MS = 600000;
static uint8_t stilleInFolge = 0;
static const uint8_t WLAN_FEHL_BIS_NEUSTART = 6;
// 1.19.0 (19.12.2026): kein WiFi.end() mehr. An der Saeule gemessen: danach ist das Board wieder im WLAN, seine
// Server nehmen aber nichts mehr an - und der Stille-Neustart sperrte dann die Tasten (Anlauf, "BOX MELDET SICH AN").
// Max: bei WLAN-Ausfall soll die Box "ohne dass man was sieht" ueber das Display weiterlaufen, keine Tasten sperren.
// Darum: solange das Display die Box ueber die Adern liest, wird wegen des WLANs NIE neu gestartet und nichts
// zurueckgesetzt - es wird nur weiter versucht, sich zu verbinden. Ohne Display bleibt der volle Neustart.
static const unsigned long STILLE_LANG_MS = 1800000;
static const bool FUNK_WECHSELN = false;     // der Wechsel zum staerksten Repeater brauchte WiFi.end(): abgeschaltet
static uint16_t wlanVersuche = 0;
static uint16_t wlanVerbindungen = 0;
static uint8_t  wlanFehl = 0;
static bool serverLaeuft = false;
static unsigned long verbundenSeit = 0;

static const unsigned long ANMELDUNG_TAG_MS = 86400000UL;
static const unsigned long ANMELDUNG_PAUSE_MS = 120000UL;
static const unsigned long ANMELDUNG_SCHONZEIT_MS = 15000;
static const unsigned long ANMELDUNG_NACHSICHT_MS = 90000;
static unsigned long anmeldungZuletzt = 0;
static unsigned long anmeldungFruehestens = 0;
static unsigned long anmeldungPause = 0;
static bool anmeldungOk = false;
static String anmeldungText = "noch nicht versucht";
static bool anmeldungLaeuft = false;

static bool adresseDa() {
  return wlanDa() && WiFi.localIP()[0] != 0;
}

// Der Server startet, sobald die Verbindung steht - ohne jede Bedingung.
static void serverSicherstellen() {
  if (serverLaeuft || WiFi.status() != WL_CONNECTED) return;
  server.begin();
  sseServer.begin();
  serverLaeuft = true;
  wlanVerbindungen++;
  Serial.print("Server laeuft, IP ");
  Serial.println(WiFi.localIP());
  anmeldungZuletzt = 0;
  anmeldungFruehestens = millis() + ANMELDUNG_SCHONZEIT_MS;
  verbundenSeit = millis();
}

// ------------------------------------------------------------------ Funkpflege (seit 1.12.0)
// Im Mesh (Fritzbox und Repeater mit demselben Namen) nimmt der WLAN-Baustein den ersten Zugangspunkt, der
// antwortet - nicht den staerksten -, und bleibt an ihm kleben. Eine Wunschadresse nimmt er nicht an (nur Name
// und Kennwort). Darum: suchen, vergleichen, und wenn ein anderer deutlich staerker ist, so oft neu verbinden,
// bis er es ist (hoechstens FUNK_VERSUCHE mal). Max am 15.12.2026: "die paar Sekunden sind mir das wert".
// Gesucht wird 20 s nach jedem Verbinden und danach alle zehn Minuten, solange der Empfang schwach ist.
// Das Suchen haelt die Schleife ein paar Sekunden auf: Taster zaehlt derweil der Zeitgeber, und das Display
// liest sie ueber die Adern weiter.
static const int FUNK_SCHWACH_DBM = -70;             // besser als das: nichts suchen
static const int FUNK_GEWINN_DB = 8;                 // so viel staerker muss der andere sein
static const uint8_t FUNK_VERSUCHE = 4;
static const uint32_t FUNK_NACH_VERBINDEN_MS = 20000, FUNK_ABSTAND_MS = 600000, FUNK_ABSTAND_MAX_MS = 7200000;
static uint32_t funkAbstand = FUNK_ABSTAND_MS;        // waechst, wenn das Wechseln nicht gelingt (der Baustein nimmt dann immer denselben)
static char funkEigen[18] = "", funkBester[18] = "";
static int funkEigenRssi = 0, funkBesterRssi = 0;
static uint32_t funkZuletzt = 0, funkSuchen = 0, funkWechsel = 0, funkVersuche = 0;
static unsigned long funkVerbundenGesehen = 0;       // verbundenSeit, fuer das schon gesucht wurde

// Zwei Adressen gleich? Der Baustein liefert die eigene und die gefundenen nicht sicher in derselben
// Reihenfolge der Bytes - darum gilt auch die gespiegelte.
static bool funkGleich(const uint8_t* a, const uint8_t* b) {
  bool vor = true, rueck = true;
  for (uint8_t i = 0; i < 6; i++) { if (a[i] != b[i]) vor = false; if (a[i] != b[5 - i]) rueck = false; }
  return vor || rueck;
}
static void funkText(char* ziel, const uint8_t* a) {
  snprintf(ziel, 18, "%02X:%02X:%02X:%02X:%02X:%02X", a[0], a[1], a[2], a[3], a[4], a[5]);
}

static void wlanVerbinden();

static void funkPflegen() {
  if (!wlanDa() || !verbundenSeit || updateWunsch) return;
  const uint32_t jetzt = millis();
  const bool neuVerbunden = funkVerbundenGesehen != verbundenSeit && jetzt - verbundenSeit >= FUNK_NACH_VERBINDEN_MS;
  const bool faellig = funkZuletzt && (uint32_t)(jetzt - funkZuletzt) >= funkAbstand;
  if (!neuVerbunden && !faellig) return;
  if (EINGAENGE[1].an) return;                        // Starttaster gehalten (es wird gedimmt): spaeter
  funkVerbundenGesehen = verbundenSeit;
  funkZuletzt = jetzt ? jetzt : 1;
  const int eigenJetzt = WiFi.RSSI();
  if (faellig && !neuVerbunden && eigenJetzt != 0 && eigenJetzt > FUNK_SCHWACH_DBM) { funkEigenRssi = eigenJetzt; return; }
  uint8_t eigen[6] = {0, 0, 0, 0, 0, 0}, bester[6] = {0, 0, 0, 0, 0, 0}, b[6];
  WiFi.BSSID(eigen);
  funkText(funkEigen, eigen);
  wdFrisch();
  const int8_t n = WiFi.scanNetworks();
  wdFrisch();
  funkSuchen++;
  int besterRssi = -1000, eigenRssi = -1000;
  for (int8_t i = 0; i < n; i++) {
    if (strcmp(WiFi.SSID(i), WLAN_SSID)) continue;
    const int r = WiFi.RSSI(i);
    if (!WiFi.BSSID(i, b)) continue;
    if (funkGleich(b, eigen)) { if (r > eigenRssi) eigenRssi = r; }
    if (r > besterRssi) { besterRssi = r; memcpy(bester, b, 6); }
  }
  if (eigenRssi == -1000) eigenRssi = eigenJetzt ? eigenJetzt : -100;      // den eigenen nicht gefunden: was die Verbindung sagt
  funkEigenRssi = eigenRssi;
  funkBesterRssi = besterRssi == -1000 ? 0 : besterRssi;
  if (besterRssi == -1000) { funkBester[0] = 0; geaendert = true; return; }
  funkText(funkBester, bester);
  geaendert = true;
  Serial.print("Funk: eigener "); Serial.print(funkEigen); Serial.print(" "); Serial.print(eigenRssi);
  Serial.print(" dBm, bester "); Serial.print(funkBester); Serial.print(" "); Serial.print(besterRssi); Serial.println(" dBm");
  if (!FUNK_WECHSELN || funkGleich(bester, eigen) || besterRssi < eigenRssi + FUNK_GEWINN_DB) { funkAbstand = FUNK_ABSTAND_MS; return; }
  // neu verbinden, bis es der beste ist
  bool geschafft = false;
  for (uint8_t v = 0; v < FUNK_VERSUCHE; v++) {
    funkVersuche++;
    WiFi.disconnect();                                // (abgeschaltet, siehe FUNK_WECHSELN)
    wlanVergessen();
    serverLaeuft = false;
    delay(1500);
    wdFrisch();
    wlanVerbinden();
    if (WiFi.status() != WL_CONNECTED) continue;
    WiFi.BSSID(eigen);
    funkText(funkEigen, eigen);
    funkEigenRssi = WiFi.RSSI();
    if (funkGleich(bester, eigen)) { funkWechsel++; geschafft = true; Serial.println("Funk: haengt jetzt am besten"); break; }
  }
  funkAbstand = geschafft ? FUNK_ABSTAND_MS : (funkAbstand >= FUNK_ABSTAND_MAX_MS / 2 ? FUNK_ABSTAND_MAX_MS : funkAbstand * 2);
  verbundenSeit = millis();
  funkVerbundenGesehen = verbundenSeit;              // danach nicht gleich wieder suchen
  funkZuletzt = millis() ? millis() : 1;
  letzteAnfrage = millis();                           // die Stille-Wache faengt neu an zu zaehlen
  geaendert = true;
}

static void wlanVerbinden() {
  wlanVergessen();
  if (WiFi.status() == WL_CONNECTED) { serverSicherstellen(); return; }
  wlanVersuche++;
  Serial.print("WLAN ");
  Serial.print(WLAN_SSID);
  Serial.print(" (Versuch ");
  Serial.print(wlanVersuche);
  Serial.print(") ");
  WiFi.setHostname(HOSTNAME);
  WiFi.begin(WLAN_SSID, WLAN_PASS);
  for (int i = 0; i < 20 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    Serial.print(".");
    wdFrisch();
  }
  if (WiFi.status() == WL_CONNECTED) {
    for (uint8_t i = 0; i < 20 && WiFi.localIP()[0] == 0; i++) { delay(250); wdFrisch(); }
    Serial.print(" verbunden, RSSI ");
    Serial.print(WiFi.RSSI());
    Serial.print(", IP ");
    Serial.println(WiFi.localIP());
    wlanFehl = 0;
    serverSicherstellen();
  } else {
    Serial.println(" nicht erreichbar");
    if (++wlanFehl >= WLAN_FEHL_BIS_NEUSTART) {
      wlanFehl = 0;
      if (!koppelLebt() && millis() > STILLE_NEUSTART_AB_MS) {
        Serial.println("Kein WLAN und kein Display - die Box startet neu");
        Serial.flush();
        delay(100);
        NVIC_SystemReset();
      }
    }
  }
}

// -------------------------------------------------------------------- JSON

static String jsonText(const char* s) {
  String out = "\"";
  for (const char* p = s; *p; p++) {
    if (*p == '"' || *p == '\\') { out += '\\'; out += *p; }
    else if ((unsigned char)*p < 0x20) out += ' ';
    else out += *p;
  }
  out += '"';
  return out;
}

extern "C" char* sbrk(int incr);
static int freierRam() {
  char oben;
  return &oben - reinterpret_cast<char*>(sbrk(0));
}

// ------------------------------------------------------------------ Kopplung zum runden Display
//
// Seit 1.10.0 (Max, 15.12.2026): zwei Adern zum ESP32 des Displays, I2C. Der ESP fragt, die Box antwortet
// (Slave 0x42) - so braucht die Box dafuer keine Zeit in loop(), alles laeuft in der Unterbrechung des
// I2C-Bausteins. Darum hier: keine Strings, kein Speicher, nur feste Puffer.
//
//   ESP schreibt 6 Byte:  0xB1, vier Byte Probe, Pruefsumme (XOR ueber die fuenf davor, dann ^0x5A)
//   ESP schreibt 11 Byte: 0xB2, Nummer, Ziel (0 LED Start, 1 LED Not-Aus, 255 beide), Schalter (Bit 0 an,
//                         Bit 1 im Wechsel), Takt in ms (2 Byte), Dauer in ms (4 Byte), Pruefsumme wie oben
//                         - ein LED-Befehl, derselbe wie POST /api/led/...
//   ESP liest 20 Byte:    0xB0, Fassung 2, Lage, Zaehler Start / Hauptschalter / Not-Aus (je 16 Bit),
//                         die vier Probe-Byte zurueck, laufende Nummer, Laufzeit in s (3 Byte),
//                         Nummer des letzten angenommenen LED-Befehls, Pruefsumme CRC16 (2 Byte)
//   Lage: Bit 0 Hauptschalter, 1 Starttaster, 2 Not-Aus, 3 Anlauf frei, 4 WLAN da,
//         5 LED Starttaster leuchtet, 6 LED Not-Aus leuchtet
//
// Seit 1.11.0 traegt die Verbindung: das Display gibt den Stand an Home Assistant weiter (auch wenn das
// WLAN der Box weg ist) und bringt LED-Befehle zurueck. Die Box entscheidet dabei weiter nichts selbst.
// Sie schaltet die Verbindung von selbst ein - aber nicht sofort (KOPPEL_START_*): haengt sich die Box
// daran einmal auf, bleibt nach dem Einschalten Zeit fuer POST /api/kopplung?an=0. Das sperrt sie bis
// zum naechsten Start, und ein Funk-Update kommt durch.
static const uint8_t KOPPEL_ADRESSE = 0x42;
static volatile bool koppelAn = false;
static volatile int8_t koppelWunsch = -1;            // -1 nichts, 0 aus, 1 an (aus dem HTTP-Teil, loop() fuehrt aus)
static volatile uint32_t koppelAnfragen = 0, koppelEmpfangen = 0, koppelFehler = 0, koppelZuletzt = 0;
static uint8_t koppelPaket[20];                      // fest: der Baustein sendet erst nach dem Rueckruf
static bool koppelGesperrt = false;                  // von Hand ausgeschaltet: bis zum naechsten Start nicht von selbst an
static uint32_t koppelWlanSeit = 0;                  // seit wann das WLAN zum ersten Mal steht
static const uint32_t KOPPEL_START_NACH_WLAN_MS = 30000;   // so lange nach dem ersten WLAN bleibt sie noch aus
static const uint32_t KOPPEL_START_OHNE_WLAN_MS = 90000;   // ohne WLAN: so lange nach dem Einschalten (bis 1.11.0: 150 s;
                                                           // 90 s lassen dem WLAN vier Versuche fuer den Rettungsweg)
// Seit 1.12.0 bringt das Display auch den Stand von Home Assistant fuer den Anlauf (Meldung 0xB3, jede Sekunde,
// solange die Box nicht frei ist): so wird die Box frei, auch wenn ihr eigenes WLAN Home Assistant nicht erreicht
// (Max am 15.12.2026: "genau deswegen haben wir doch die Verbindung gemacht"). Bits: 0 Home Assistant da,
// 1 Lichtautomatik, 2 Licht, 3-4 Arbeitsplatz (0 aus, 1 an, 2 unbekannt), 5 Not-Aus-Sperre.
static volatile bool koppelAnlaufDa = false;
static volatile uint8_t koppelAnlaufBits = 0;
static volatile uint32_t koppelAnlaufWann = 0;
static volatile uint32_t koppelAnlaufMeldungen = 0;
static const uint32_t ANLAUF_KABEL_FRISCH_MS = 5000;
// ... und kann die Box neu starten lassen (0xB4), falls ihr WLAN sich nicht mehr faengt.
static volatile bool koppelNeustart = false;
// Antwortet das Display gerade ueber die Adern? Dann ist die Box bedienbar, auch ohne WLAN.
static bool koppelLebt() { return koppelAn && koppelAnfragen && (uint32_t)(millis() - koppelZuletzt) < 3000; }
// Spricht Home Assistant gerade ueber das WLAN mit der Box? (Bit 16 der Lage: daran zeigt das Display sein Symbol)
static bool wlanTraegt() { return wlanGemerkt && letzteAnfrage && (uint32_t)(millis() - letzteAnfrage) < 60000; }
static volatile uint8_t koppelLedNummer = 0;         // Nummer des letzten angenommenen LED-Befehls
static volatile uint32_t koppelLedBefehle = 0;
static volatile uint8_t koppelProbe[4] = {0, 0, 0, 0};
static volatile uint8_t koppelNummer = 0;
// Zum Einmessen (1.10.1): Eingangspegel "SMBus" (HIGH ab 2,2 V statt ab 3,5 V) und die eingebauten Pull-ups
// lassen sich beim Einschalten waehlen; der letzte verworfene Rahmen wird festgehalten.
static bool koppelSmbus = true, koppelPullup = false;   // ohne SMBus-Schwelle kommt fast nichts an (gemessen am 15.12.2026)
static volatile uint8_t koppelFalsch[6] = {0, 0, 0, 0, 0, 0};
static volatile uint8_t koppelFalschLaenge = 0;

static uint16_t koppelCrc(const uint8_t* d, uint8_t n) {
  uint16_t c = 0xFFFF;
  for (uint8_t i = 0; i < n; i++) {
    c ^= (uint16_t)d[i] << 8;
    for (uint8_t b = 0; b < 8; b++) c = (c & 0x8000) ? (uint16_t)((c << 1) ^ 0x1021) : (uint16_t)(c << 1);
  }
  return c;
}

static void koppelAnfrage() {                        // der ESP will lesen (Unterbrechung)
  uint8_t lage = 0;
  if (EINGAENGE[0].an) lage |= 1;
  if (EINGAENGE[1].an) lage |= 2;
  if (EINGAENGE[2].an) lage |= 4;
  if (anlaufPhase == A_FREI) lage |= 8;
  if (wlanTraegt()) lage |= 16;
  // Bit 7 (seit 1.12.0): der Stand von Home Assistant fuer den Anlauf kommt ueber die Adern an - daran erkennt
  // das Display, dass diese Box sich ueber das Kabel freigeben kann
  if (koppelAnlaufDa && (uint32_t)(millis() - koppelAnlaufWann) < ANLAUF_KABEL_FRISCH_MS) lage |= 128;
  if (LEUCHTEN[0].live) lage |= 32;
  if (LEUCHTEN[1].live) lage |= 64;
  koppelPaket[0] = 0xB0;
  koppelPaket[1] = 2;
  koppelPaket[2] = lage;
  const uint16_t zs = (uint16_t)EINGAENGE[1].zaehler, zh = (uint16_t)EINGAENGE[0].zaehler, zn = (uint16_t)EINGAENGE[2].zaehler;
  koppelPaket[3] = zs >> 8; koppelPaket[4] = zs & 0xFF;
  koppelPaket[5] = zh >> 8; koppelPaket[6] = zh & 0xFF;
  koppelPaket[7] = zn >> 8; koppelPaket[8] = zn & 0xFF;
  for (uint8_t i = 0; i < 4; i++) koppelPaket[9 + i] = koppelProbe[i];
  koppelPaket[13] = koppelNummer;
  koppelNummer = koppelNummer + 1;
  const uint32_t lauf = millis() / 1000;
  koppelPaket[14] = (lauf >> 16) & 0xFF; koppelPaket[15] = (lauf >> 8) & 0xFF; koppelPaket[16] = lauf & 0xFF;
  koppelPaket[17] = koppelLedNummer;
  const uint16_t c = koppelCrc(koppelPaket, 18);
  koppelPaket[18] = c >> 8; koppelPaket[19] = c & 0xFF;
  Wire.write(koppelPaket, sizeof(koppelPaket));
  koppelAnfragen = koppelAnfragen + 1;
  koppelZuletzt = millis();
}

static void koppelEmpfang(int n) {                   // der ESP hat geschrieben (Unterbrechung)
  uint8_t d[13];
  uint8_t i = 0;
  while (Wire.available()) {
    const uint8_t b = (uint8_t)Wire.read();
    if (i < sizeof(d)) d[i] = b;
    i++;
  }
  (void)n;
  if (i == 11 && d[0] == 0xB2) {                     // ein LED-Befehl
    uint8_t x = 0x5A;
    for (uint8_t k = 0; k < 10; k++) x ^= d[k];
    if (x != d[10] || (d[2] >= LEUCHTEN_ANZAHL && d[2] != 255)) { koppelFehler = koppelFehler + 1; return; }
    const bool an = d[3] & 1, wechsel = d[3] & 2;
    long p = ((long)d[4] << 8) | d[5];
    if (p > 1 && p < TAKT_MIN_MS) p = TAKT_MIN_MS;
    if (p > TAKT_MAX_MS) p = TAKT_MAX_MS;
    long dauer = (long)(((uint32_t)d[6] << 24) | ((uint32_t)d[7] << 16) | ((uint32_t)d[8] << 8) | d[9]);
    if (dauer < 0) dauer = 0;
    if (dauer > 600000L) dauer = 600000L;
    // wie der HTTP-Teil: im Anlauf nur merken, sonst stellen - unter gesperrten Unterbrechungen,
    // damit der Zeitgeber nie einen halben Befehl sieht
    const uint32_t maske = __get_PRIMASK();
    __disable_irq();
    const uint32_t ab = millis();
    for (uint8_t l = 0; l < LEUCHTEN_ANZAHL; l++) {
      if (d[2] != 255 && d[2] != l) continue;
      const uint16_t versatz = (d[2] == 255 && wechsel && (l & 1) && p > 1) ? (uint16_t)(p / 2) : 0;
      if (anlaufPhase != A_FREI) ledWunsch[l] = LedWunsch{true, an, p, dauer, versatz};
      else ledStellen(l, an, p, dauer, ab, versatz);
    }
    koppelLedNummer = d[1];
    if (!maske) __enable_irq();
    koppelLedBefehle = koppelLedBefehle + 1;
    koppelEmpfangen = koppelEmpfangen + 1;
    koppelZuletzt = millis();
    geaendert = true;
    return;
  }
  if (i == 12 && (d[0] == 0xB5 || d[0] == 0xB6)) {   // Farbe einer RGB-LED, kommt vor dem LED-Befehl: B5 Not-Aus (seit 1.17.0), B6 Starttaster (1.18.0)
    const uint8_t led = d[0] == 0xB5 ? 1 : 0;
    uint8_t x = 0x5A;
    for (uint8_t k = 0; k < 11; k++) x ^= d[k];
    if (x != d[11] || d[7] > E_SAEGE) { koppelFehler = koppelFehler + 1; return; }
    const bool anlauf = anlaufPhase != A_FREI;
    RgbBild b = anlauf ? (rgbWunschDa[led] ? rgbWunsch[led] : rgbOhneWunsch(led)) : rgbs[led];
    memcpy(b.c1, d + 1, 3);
    memcpy(b.c2, d + 4, 3);
    b.effekt = d[7];
    if (d[8] >= 1 && d[8] <= 100) b.hell = d[8];
    const uint16_t per = ((uint16_t)d[9] << 8) | d[10];
    if (per >= 200) b.periode = per;
    static const char HEXZ[] = "0123456789abcdef";       // der Name ist hier die Farbe selbst
    for (uint8_t k = 0; k < 3; k++) { b.name[2 * k] = HEXZ[d[1 + k] >> 4]; b.name[2 * k + 1] = HEXZ[d[1 + k] & 15]; }
    b.name[6] = 0;
    if (b.effekt == E_BUNT) strcpy(b.name, "bunt");
    else if (b.effekt == E_REGENBOGEN) strcpy(b.name, "regenbogen");
    const uint32_t maske = __get_PRIMASK();
    __disable_irq();
    if (anlauf) { rgbWunsch[led] = b; rgbWunschDa[led] = true; } else rgbs[led] = b;
    if (!maske) __enable_irq();
    koppelEmpfangen = koppelEmpfangen + 1;
    koppelZuletzt = millis();
    return;
  }
  if (i == 4 && d[0] == 0xB3) {                      // Stand von Home Assistant fuer den Anlauf
    if ((uint8_t)(d[1] ^ 0xFF) != d[2] || (uint8_t)(d[0] ^ d[1] ^ d[2] ^ 0x5A) != d[3]) { koppelFehler = koppelFehler + 1; return; }
    koppelAnlaufBits = d[1];
    koppelAnlaufWann = millis();
    koppelAnlaufDa = true;
    koppelAnlaufMeldungen = koppelAnlaufMeldungen + 1;
    koppelEmpfangen = koppelEmpfangen + 1;
    koppelZuletzt = millis();
    return;
  }
  if (i == 3 && d[0] == 0xB4) {                      // Neustart bestellt
    if (d[1] != 0x52 || (uint8_t)(d[0] ^ d[1] ^ 0x5A) != d[2]) { koppelFehler = koppelFehler + 1; return; }
    koppelNeustart = true;
    koppelEmpfangen = koppelEmpfangen + 1;
    koppelZuletzt = millis();
    return;
  }
  if (i != 6 || d[0] != 0xB1 || (uint8_t)(d[0] ^ d[1] ^ d[2] ^ d[3] ^ d[4] ^ 0x5A) != d[5]) {
    koppelFehler = koppelFehler + 1;
    koppelFalschLaenge = i;
    for (uint8_t k = 0; k < 6; k++) koppelFalsch[k] = k < i ? d[k] : 0;
    return;
  }
  for (uint8_t k = 0; k < 4; k++) koppelProbe[k] = d[1 + k];
  koppelEmpfangen = koppelEmpfangen + 1;
  koppelZuletzt = millis();
}

// aus loop(): ein Wunsch aus dem HTTP-Teil wird hier ausgefuehrt, nie in der Anfrage selbst
static void koppelPflegen() {
  // von selbst einschalten - mit Abstand zum Start (siehe oben)
  if (!koppelWlanSeit && wlanGemerkt) koppelWlanSeit = millis() ? millis() : 1;
  if (koppelWunsch < 0 && !koppelAn && !koppelGesperrt
      && ((koppelWlanSeit && (uint32_t)(millis() - koppelWlanSeit) >= KOPPEL_START_NACH_WLAN_MS) || millis() >= KOPPEL_START_OHNE_WLAN_MS))
    koppelWunsch = 1;
  if (koppelWunsch < 0) return;
  const bool an = koppelWunsch == 1;
  koppelWunsch = -1;
  if (an == koppelAn) return;
  if (an) {
    koppelAnfragen = koppelEmpfangen = koppelFehler = 0;
    Wire.onRequest(koppelAnfrage);
    Wire.onReceive(koppelEmpfang);
    Wire.begin(KOPPEL_ADRESSE);
    // Die Bibliothek schaltet die eingebauten Pull-ups ein - die gehen nach 5 V. Wieder aus: die
    // Leitungen haengen ueber 2 kOhm an 3,3 V, mehr soll der ESP nicht sehen.
    if (!koppelPullup) {
      R_IOPORT_PinCfg(&g_ioport_ctrl, g_pin_cfg[WIRE_SDA_PIN].pin, (uint32_t)(IOPORT_CFG_DRIVE_MID | IOPORT_CFG_PERIPHERAL_PIN | IOPORT_PERIPHERAL_IIC));
      R_IOPORT_PinCfg(&g_ioport_ctrl, g_pin_cfg[WIRE_SCL_PIN].pin, (uint32_t)(IOPORT_CFG_DRIVE_MID | IOPORT_CFG_PERIPHERAL_PIN | IOPORT_PERIPHERAL_IIC));
    }
    // A4/A5 haengen am I2C-Baustein 1. "SMBus" stellt seine Eingaenge auf die niedrigere Schwelle.
    R_IIC1->ICMR3_b.SMBS = koppelSmbus ? 1 : 0;
    koppelAn = true;
    Serial.println("Kopplung: an (I2C-Slave 0x42 an A4/A5)");
  } else {
    Wire.end();
    // end() laesst die Pull-ups nach 5 V an: auch hier aus, die Pins sind dann schlichte Eingaenge
    R_IOPORT_PinCfg(&g_ioport_ctrl, g_pin_cfg[WIRE_SDA_PIN].pin, (uint32_t)IOPORT_CFG_PORT_DIRECTION_INPUT);
    R_IOPORT_PinCfg(&g_ioport_ctrl, g_pin_cfg[WIRE_SCL_PIN].pin, (uint32_t)IOPORT_CFG_PORT_DIRECTION_INPUT);
    koppelAn = false;
    Serial.println("Kopplung: aus");
  }
}

// Ruhepegel der beiden Leitungen in mV (nur bei ausgeschalteter Kopplung): zeigt, woran die Widerstaende haengen
static int koppelPegelMv(uint8_t pin) {
  const int roh = analogRead(pin);
  R_IOPORT_PinCfg(&g_ioport_ctrl, g_pin_cfg[pin].pin, (uint32_t)IOPORT_CFG_PORT_DIRECTION_INPUT);
  return (int)((long)roh * 5000L / 1023L);
}

// Was nach aussen gilt: immer der echte Stand. Im Anlauf blendet Home Assistant ihn aus (Phase steht dabei).
static bool gemeldet(uint8_t i) { return EINGAENGE[i].an; }

static String stateJson() {
  String s;
  s.reserve(2100);
  s += "{\"name\":\"Schaltbox\",\"typ\":\"box\",\"version\":\"" + String(VERSION) + "\"";
  s += ",\"board\":\"" + String(BOARD) + "\"";
  static char puffer[20] = "";
  static String ipText;
  static int rssi = 0;
  static uint32_t funkGelesen = 0;
  if (!puffer[0]) {
    uint8_t mac[6];
    WiFi.macAddress(mac);
    snprintf(puffer, sizeof(puffer), "%02X:%02X:%02X:%02X:%02X:%02X",
             mac[5], mac[4], mac[3], mac[2], mac[1], mac[0]);
  }
  if (!funkGelesen || (uint32_t)(millis() - funkGelesen) > 5000 || !ipText.length()) {
    ipText = WiFi.localIP().toString();
    rssi = WiFi.RSSI();
    funkGelesen = millis() ? millis() : 1;
  }
  s += ",\"mac\":\"" + String(puffer) + "\"";
  s += ",\"ip\":\"" + ipText + "\"";
  s += ",\"rssi\":" + String(rssi);
  s += ",\"schleife_ms\":{\"mittel\":" + String(schleifeMittelMs) + ",\"max\":" + String(schleifeMaxMs) + "}";
  s += ",\"uptime_s\":" + String(millis() / 1000);
  s += ",\"events_port\":" + String(SSE_PORT);
  s += ",\"led_alle\":true";               // diese Fassung kann /api/led/alle
  s += ",\"led_dauer\":true";              // ... und dauer= / wechsel=
  s += ",\"matrix\":{\"modus\":\"" + String(MATRIX_NAMEN[matrixModus]) + "\",\"text\":" + jsonText(matrixText);
  {
    char hex[25];
    for (uint8_t y = 0; y < 8; y++) snprintf(hex + y * 3, 4, "%03X", (unsigned)(matrixPunkte[y] & 0x0FFF));
    s += ",\"punkte\":\"" + String(hex) + "\"";
  }
  s += ",\"tempo\":" + String(matrixTempo) + ",\"befristet\":" + String(matrixBefristet ? "true" : "false") + "}";
  s += ",\"ram_frei\":" + String(freierRam());
  s += ",\"kopplung\":{\"an\":" + String(koppelAn ? "true" : "false") + ",\"anfragen\":" + String(koppelAnfragen)
       + ",\"empfangen\":" + String(koppelEmpfangen) + ",\"fehler\":" + String(koppelFehler)
       + ",\"vor_ms\":" + String(koppelAn && (koppelAnfragen || koppelEmpfangen) ? (uint32_t)(millis() - koppelZuletzt) : 0)
       + ",\"fassung\":2,\"led_befehle\":" + String(koppelLedBefehle) + ",\"gesperrt\":" + String(koppelGesperrt ? "true" : "false")
       + ",\"anlauf_meldungen\":" + String(koppelAnlaufMeldungen) + "}";
  s += ",\"funk\":{\"bssid\":" + jsonText(funkEigen) + ",\"rssi\":" + String(funkEigenRssi) + ",\"bester\":" + jsonText(funkBester)
       + ",\"bester_rssi\":" + String(funkBesterRssi) + ",\"suchen\":" + String(funkSuchen) + ",\"wechsel\":" + String(funkWechsel)
       + ",\"versuche\":" + String(funkVersuche) + ",\"vor_s\":" + String(funkZuletzt ? (millis() - funkZuletzt) / 1000 : 0) + "}";
  s += ",\"start_grund\":" + jsonText(startGrund);
  s += ",\"wlan_verbindungen\":" + String(wlanVerbindungen);
  s += ",\"wlan_versuche\":" + String(wlanVersuche);
  s += ",\"stille_neustarts\":" + String(stilleNeustarts);
  s += ",\"update\":{\"stand\":\"" + String(updateStand) + "\",\"schritt\":\"" + String(updateSchritt)
       + "\",\"code\":" + String(updateCode) + "}";
  s += ",\"anlauf\":{\"phase\":\"" + String(ANLAUF_NAMEN[anlaufPhase]) + "\",\"hinweis\":" + jsonText(anlaufHinweis);
  s += ",\"ha\":" + String(anlaufHaDa ? "true" : "false") + ",\"anzeige\":" + String(anlaufAnzeigeDa ? "true" : "false");
  s += ",\"ohne_anzeige\":" + String(anlaufOhneAnzeige ? "true" : "false");
  s += ",\"kabel\":" + String(anlaufKabel ? "true" : "false") + ",\"grund\":" + jsonText(anlaufGrund);
  s += ",\"arbeitsplatz\":" + String(anlaufArbeitsplatz == 2 ? "null" : (anlaufArbeitsplatz ? "true" : "false"));
  s += ",\"sperre\":" + String(anlaufSperre ? "true" : "false") + "}";
  s += ",\"ha_anmeldung\":{\"ok\":" + String(anmeldungOk ? "true" : "false");
  s += ",\"text\":" + jsonText(anmeldungText.c_str()) + "}";
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++)
    s += ",\"" + String(EINGAENGE[i].key) + "\":" + String(gemeldet(i) ? "true" : "false");
  s += ",\"eingaenge\":[";
  const uint32_t jetzt = millis();
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++) {
    const Eingang& e = EINGAENGE[i];
    if (i) s += ",";
    s += "{\"key\":\"" + String(e.key) + "\",\"name\":\"" + String(e.name) + "\",\"gpio\":" + String(e.pin);
    s += ",\"an\":" + String(gemeldet(i) ? "true" : "false");
    s += ",\"pegel\":" + String(e.roh ? 0 : 1);
    s += ",\"seit_s\":" + String((jetzt - e.seit) / 1000);
    s += ",\"zaehler\":" + String(e.zaehler) + "}";
  }
  s += "],\"leds\":[";
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    const Leuchte& l = LEUCHTEN[i];
    if (i) s += ",";
    s += "{\"key\":\"" + String(l.key) + "\",\"name\":\"" + String(l.name) + "\",\"gpio\":" + String(l.pin);
    s += ",\"an\":" + String(l.an ? "true" : "false");
    s += ",\"live\":" + String(l.live ? "true" : "false");
    s += ",\"takt_ms\":" + String(l.an ? l.takt : 0);
    s += ",\"farbe\":\"" + String(rgbs[i].name) + "\",\"effekt\":\"" + String(EFFEKTE[rgbs[i].effekt]) + "\",\"hell\":" + String(rgbs[i].hell);
    if (i == IDX_RGB) s += String("")
                           + ",\"pwm\":" + String(pwmLaeuft ? "true" : "false") + ",\"nacht\":" + String(nachtRuhe ? "true" : "false");
    s += ",\"befristet\":" + String(l.an && l.befristet ? "true" : "false") + "}";
  }
  s += "]}";
  return s;
}

// ----------------------------------------------- Anmeldung bei Home Assistant

static void httpBedienen();   // vorab

// Warten, ohne taub zu werden: Home Assistant fragt die Box mitten in der
// Anmeldung selbst ab.
static void warten(unsigned long ms) {
  const unsigned long bis = millis() + ms;
  while (millis() < bis) {
    if (WiFi.status() == WL_CONNECTED) httpBedienen();
    delay(1);
    wdFrisch();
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
    unsigned long letzte = millis();
    while (millis() < bis && antwort.length() < 1200) {
      if (c.available()) { antwort += (char)c.read(); letzte = millis(); }
      else if (millis() - letzte > 500) break;
      else warten(2);
    }
  }
  return code;
}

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
  geaendert = true;
  Serial.print("Anmeldung: ");
  Serial.println(text);
}

static bool anmeldungZuFrueh() {
  return verbundenSeit && millis() - verbundenSeit < ANMELDUNG_NACHSICHT_MS;
}

// Ein Fehlschlag kurz nach dem Verbinden ist kein Befund: still neu versuchen.
static bool spaeterNochmal(int code) {
  if (code || !anmeldungZuFrueh()) return false;
  anmeldungFruehestens = millis() + ANMELDUNG_SCHONZEIT_MS;
  Serial.println("Anmeldung: noch kein Kontakt, Verbindung ist jung - neuer Versuch");
  return true;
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
    if (!spaeterNochmal(0)) anmeldungMerken(false, "Home Assistant nicht erreichbar");
    return;
  }
  String antwort;
  int code = haSchritt(c, "/api/config/config_entries/flow", "{\"handler\":\"ha_wecker\"}", antwort);
  if (code != 200) {
    c.stop();
    anmeldungLaeuft = false;
    if (code == 401) anmeldungMerken(false, "Token abgelehnt (401)");
    else if (!spaeterNochmal(code)) anmeldungMerken(false, "Antwort " + String(code) + " auf den Einrichtungsablauf");
    return;
  }
  const String flow = jsonWert(antwort, "flow_id");
  if (!flow.length()) { c.stop(); anmeldungLaeuft = false; anmeldungMerken(false, "keine flow_id in der Antwort"); return; }
  const String pfad = "/api/config/config_entries/flow/" + flow;

  code = haSchritt(c, pfad, "{\"next_step_id\":\"box\"}", antwort);
  if (code != 200 || antwort.indexOf("\"step_id\":\"box\"") < 0) {
    c.stop();
    anmeldungLaeuft = false;
    if (!spaeterNochmal(code)) anmeldungMerken(false, "HA Wecker kennt keine Schaltbox (Antwort " + String(code) + ")");
    return;
  }
  const String ip = WiFi.localIP().toString();
  code = haSchritt(c, pfad, "{\"name\":\"Schaltbox\",\"host\":\"" + ip + "\"}", antwort);
  c.stop();
  anmeldungLaeuft = false;
  const bool neu = antwort.indexOf("\"type\":\"create_entry\"") >= 0;
  const bool schon = antwort.indexOf("already_configured") >= 0;
  if (code == 200 && (neu || schon)) {
    anmeldungMerken(true, ip + (neu ? " - Geraet neu angelegt" : " - Adresse steht"));
    return;
  }
  if (!spaeterNochmal(code)) anmeldungMerken(false, "abgelehnt (" + String(code) + "): " + antwort.substring(0, 60));
}

// ----------------------------------------------------------- Ereignisstrom

static const uint8_t SSE_MAX = 3;
static WiFiClient sseKlienten[SSE_MAX];
static unsigned long sseLeben = 0;
static uint32_t letzteSignatur = 0xFFFFFFFFu;

static void sseSenden() {
  bool einer = false;
  for (uint8_t i = 0; i < SSE_MAX; i++) if (sseKlienten[i]) einer = true;
  if (!einer) return;
  // in einem Stueck: jeder einzelne Schreibaufruf kostet eine Runde zum WLAN-Baustein
  const String daten = "data: " + stateJson() + "\n\n";
  for (uint8_t i = 0; i < SSE_MAX; i++)
    if (sseKlienten[i] && sseKlienten[i].connected()) sseKlienten[i].print(daten);
}

// Der logische Zustand - Blinken selbst loest nichts aus.
static uint32_t signatur() {
  uint32_t s = anmeldungOk ? 1u : 0u;
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++) s = (s << 1) | (gemeldet(i) ? 1u : 0u);
  s = (s << 2) | anlaufPhase;
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    s = (s << 1) | (LEUCHTEN[i].an ? 1u : 0u);
    s = (s << 1) | (LEUCHTEN[i].takt ? 1u : 0u);
  }
  return s;
}

static void sseAnnehmen() {
  WiFiClient neu = sseServer.available();
  if (!neu) return;
  neu.setTimeout(40);
  while (neu.available()) {
    String zeile = neu.readStringUntil('\n');
    if (zeile.length() <= 1) break;
  }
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
  neu.stop();
}

static void ssePflegen() {
  // Neue Zuhoerer nur alle 250 ms annehmen - eine Aenderung aber sofort senden:
  // ein Tastendruck soll in Home Assistant nicht erst nach einer Viertelsekunde
  // ankommen.
  static uint32_t letzteAnnahme = 0;
  if (millis() - letzteAnnahme > 250) {
    letzteAnnahme = millis();
    sseAnnehmen();
  }
  // Ein offener Ereignisstrom ist KEIN Lebenszeichen: eine abgerissene Verbindung (Home Assistant
  // neu gestartet, WLAN kurz weg) meldet sich oft noch lange als "verbunden". Am 8.12.2026 war die
  // Box so 40 Minuten lang nicht erreichbar und hielt sich selbst fuer gesund. Es zaehlen nur echte
  // Anfragen (httpBedienen) - Home Assistant fragt alle 15 Sekunden.
  const uint32_t jetzt = signatur();
  if (jetzt != letzteSignatur || geaendert) {
    geaendert = false;
    letzteSignatur = jetzt;
    sseSenden();
  }
  if (millis() - sseLeben > 15000) {
    sseLeben = millis();
    for (uint8_t i = 0; i < SSE_MAX; i++)
      if (sseKlienten[i] && sseKlienten[i].connected()) sseKlienten[i].print(": ping\n\n");
  }
}

// -------------------------------------------------------------------- HTTP

static String argWert(const String& ziel, const char* name) {
  String such = String(name) + "=";
  int p = ziel.indexOf("?" + such);
  if (p < 0) p = ziel.indexOf("&" + such);
  if (p < 0) return "";
  p += such.length() + 1;
  int ende = ziel.indexOf('&', p);
  return ende < 0 ? ziel.substring(p) : ziel.substring(p, ende);
}

static int hexWert(char z) {
  if (z >= '0' && z <= '9') return z - '0';
  if (z >= 'a' && z <= 'f') return z - 'a' + 10;
  if (z >= 'A' && z <= 'F') return z - 'A' + 10;
  return -1;
}

// %XX und + aufloesen; nur druckbares ASCII bleibt (die Schrift der Matrix
// kennt nichts anderes - Umlaute schreibt Home Assistant vorher um).
static void urlEntschluesseln(const String& roh, char* ziel, size_t platz) {
  size_t n = 0;
  for (unsigned int i = 0; i < roh.length() && n + 1 < platz; i++) {
    char z = roh[i];
    if (z == '+') z = ' ';
    else if (z == '%' && i + 2 < roh.length() && hexWert(roh[i + 1]) >= 0 && hexWert(roh[i + 2]) >= 0) {
      z = (char)(hexWert(roh[i + 1]) * 16 + hexWert(roh[i + 2]));
      i += 2;
    }
    if (z >= 0x20 && z < 0x7F) ziel[n++] = z;
  }
  ziel[n] = 0;
}

static bool wahr(const String& v) {
  return v == "1" || v.equalsIgnoreCase("true") || v.equalsIgnoreCase("on") || v.equalsIgnoreCase("an");
}

// Kopf und Rumpf nacheinander und je in einem Stueck schreiben (siehe Saeule)
static void sende(WiFiClient& c, int code, const char* typ, const String& body) {
  String k;
  k.reserve(200);
  k += "HTTP/1.1 ";
  k += code;
  k += (code == 200 ? " OK" : (code == 404 ? " Not Found" : " Bad Request"));
  k += "\r\nContent-Type: ";
  k += typ;
  k += "\r\nContent-Length: ";
  k += body.length();
  k += "\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n";
  c.write((const uint8_t*)k.c_str(), k.length());
  c.write((const uint8_t*)body.c_str(), body.length());
}

static void sendeJson(WiFiClient& c, int code, const String& body) {
  sende(c, code, "application/json; charset=utf-8", body);
}

static String seite() {
  String h;
  h.reserve(1700);
  h += "<!doctype html><html lang=de><meta charset=utf-8><meta name=viewport content='width=device-width'>"
       "<title>Schaltbox</title><style>body{font-family:sans-serif;background:#0b0e13;color:#eee;margin:2em}"
       "h1{font-weight:300;color:#5eead4}td{padding:.4em 1em;border-bottom:1px solid #333}"
       "button{background:#5eead4;border:0;padding:.4em 1em;border-radius:4px;margin:.2em}</style>";
  h += "<h1>Schaltbox</h1><p>" + String(BOARD) + " &middot; Version " + String(VERSION) + " &middot; "
       + WiFi.localIP().toString() + " &middot; " + String(WiFi.RSSI()) + " dBm &middot; HA: " + anmeldungText + "</p><table>";
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++)
    h += "<tr><td>" + String(EINGAENGE[i].name) + "</td><td>D" + String(EINGAENGE[i].pin)
         + "</td><td><b>" + String(EINGAENGE[i].an ? "AN" : "aus") + "</b></td></tr>";
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    const String k = LEUCHTEN[i].key;
    h += "<tr><td>" + String(LEUCHTEN[i].name) + "</td><td>" + String(i == IDX_RGB ? "D9/D10/D8" : "D6/D5/D13") + "</td><td>"
         + String(LEUCHTEN[i].an ? (LEUCHTEN[i].takt ? "blinkt" : "an") : "aus")
         + " <button onclick=\"f('/api/led/" + k + "?an=1')\">an</button>"
           "<button onclick=\"f('/api/led/" + k + "?an=1&blinken=600')\">blinken</button>"
           "<button onclick=\"f('/api/led/" + k + "?an=0')\">aus</button></td></tr>";
  }
  h += "</table><script>function f(u){fetch(u,{method:'POST'}).then(()=>location.reload())}</script></html>";
  return h;
}

static bool neustartWunsch = false;
static uint32_t neustartAb = 0;

// Eine LED stellen. Nur Zuweisungen - gerufen unter gesperrten Unterbrechungen.
// Farbe, Effekt, Helligkeit und Nacht aus einem LED-Befehl; im Anlauf nur vorgemerkt
// led: 0 Starttaster, 1 Not-Aus. vor = "s": die Angaben heissen sfarbe, sfarbe2, seffekt, shell, speriode -
// so traegt ein Befehl an "alle" beide Farben (farbe... fuer den Not-Aus, sfarbe... fuer den Starttaster).
static void rgbBefehl(const String& ziel, uint8_t led, const char* vor = "") {
  nachtLesen(argWert(ziel, "nacht"));
  const bool anlauf = anlaufPhase != A_FREI;
  const String v = vor;
  RgbBild b = anlauf ? (rgbWunschDa[led] ? rgbWunsch[led] : rgbOhneWunsch(led)) : rgbs[led];
  rgbLesen(b, argWert(ziel, (v + "farbe").c_str()), argWert(ziel, (v + "farbe2").c_str()), argWert(ziel, (v + "effekt").c_str()),
           argWert(ziel, (v + "hell").c_str()).toInt(), argWert(ziel, (v + "periode").c_str()).toInt());
  if (anlauf) { rgbWunsch[led] = b; rgbWunschDa[led] = true; }
  else rgbSetzen(led, b);
}
static void ledStellen(uint8_t i, bool an, long takt, long dauer, uint32_t ab, uint16_t versatz) {
  Leuchte& l = LEUCHTEN[i];
  l.an = an;
  l.takt = (an && takt > 1) ? (uint16_t)takt : 0;
  l.ab = ab;
  l.versatz = l.takt ? versatz : 0;
  l.befristet = an && dauer > 0;
  l.bis = ab + (uint32_t)(dauer > 0 ? dauer : 0);
}

static long taktLesen(const String& ziel) {
  long p = argWert(ziel, "blinken").toInt();
  if (p > 1 && p < TAKT_MIN_MS) p = TAKT_MIN_MS;
  if (p > TAKT_MAX_MS) p = TAKT_MAX_MS;
  return p;
}

static long dauerLesen(const String& ziel) {
  long d = argWert(ziel, "dauer").toInt();
  if (d < 0) d = 0;
  if (d > 600000L) d = 600000L;          // hoechstens zehn Minuten
  return d;
}

// ---- Anlauf: Frage an Home Assistant, Vergleich, Freigabe

// Passen die Schalter zu dem, was in Home Assistant gilt? Schreibt den Hinweis; Rueckgabe: alles stimmt.
static bool anlaufSchalterStimmen() {
  const char* t = "";
  const bool haupt = EINGAENGE[0].an;
  if (EINGAENGE[2].an) t = "Not-Aus herausziehen";
  else if (anlaufSperre && haupt) t = "Hauptschalter auf Aus stellen";          // nach einem Not-Aus: erst aus
  else if (!anlaufSperre && anlaufArbeitsplatz == 1 && !haupt) t = "Hauptschalter auf Ein stellen";
  else if (!anlaufSperre && anlaufArbeitsplatz == 0 && haupt) t = "Hauptschalter auf Aus stellen";
  else if (EINGAENGE[1].an) t = "Starttaster loslassen";
  if (strcmp(t, anlaufHinweis)) { strncpy(anlaufHinweis, t, sizeof(anlaufHinweis) - 1); anlaufHinweis[sizeof(anlaufHinweis) - 1] = 0; geaendert = true; }
  return !t[0];
}

// Das Bild im Anlauf (seit 1.15.0, Max am 16.12.2026): pink = die Tasten sind noch gesperrt. Dauerhaft, solange
// die Box hochfaehrt und ihre Verbindung sucht; blinkend, wenn ein Schalter falsch steht - dann leuchtet die
// gruene LED dauerhaft dazu. Nachts bleibt alles dunkel.
static void anlaufBild(uint8_t p) {
  if (p == A_FREI) return;
  const bool schalter = p == A_SCHALTER, hell = !nachtRuhe;
  noInterrupts();
  rgb = RGB_PINK;
  rgbs[0] = RGB_ROT;                 // Starttaster: rot = der Taster tut gerade nichts (seit 1.18.0, vorher gruen)
  const uint32_t ab = millis();
  ledStellen(0, hell, 0, 0, ab, 0);
  ledStellen(IDX_RGB, hell, schalter ? 500 : 0, 0, ab, 0);
  interrupts();
}
static void anlaufPhaseSetzen(uint8_t p) {
  if (anlaufPhase == p) return;
  anlaufPhase = p;
  anlaufBild(p);
  geaendert = true;
  Serial.print("Anlauf: ");
  Serial.println(ANLAUF_NAMEN[p]);
}

static void anlaufFreigeben(const char* grund) {
  anlaufHinweis[0] = 0;
  anlaufNurKabel = false;
  strncpy(anlaufGrund, grund, sizeof(anlaufGrund) - 1);
  noInterrupts();
  for (uint8_t i = 0; i < 2; i++) {                         // nichts bestellt: Blau bzw. Gruen wie bisher
    rgbs[i] = rgbWunschDa[i] ? rgbWunsch[i] : rgbOhneWunsch(i);
    rgbWunschDa[i] = false;
  }
  const uint32_t ab = millis();
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    // i = 0: gruene LED im Starttaster (Licht brennt), i = 1: blaue LED im Not-Aus (Lichtautomatik laeuft)
    if (ledWunsch[i].da) ledStellen(i, ledWunsch[i].an, ledWunsch[i].takt, ledWunsch[i].dauer, ab, ledWunsch[i].versatz);
    else ledStellen(i, false, 0, 0, ab, 0);    // nichts bestellt: dunkel. Die Box raet kein Bild mehr (bis 1.13.0:
                                               // gruen = Licht, blau = Automatik - nachts ging so die blaue an)
    ledWunsch[i].da = false;
  }
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++) EINGAENGE[i].seit = ab;
  interrupts();
  anlaufPhase = A_FREI;
  geaendert = true;
  Serial.print("Anlauf: frei (");
  Serial.print(grund);
  Serial.println(")");
}

// Home Assistant fragen: ist das Display da, und wie steht es jetzt (Lichtautomatik, Licht, Arbeitsplatz, Sperre)?
static void anlaufFragen() {
  WiFiClient c;
  c.setConnectionTimeout(4000);
  if (!c.connect(HA_HOST, HA_PORT)) { anlaufHaDa = false; return; }
  String antwort;
  const int code = haSchritt(c, "/api/template", ANLAUF_VORLAGE, antwort);
  c.stop();
  antwort.trim();
  if (code != 200 || antwort.length() < 9) { anlaufHaDa = false; return; }
  anlaufHaDa = true;
  anlaufAnzeigeDa = antwort[0] == '1';
  anlaufAutomatik = antwort[2] == '1';
  anlaufLicht = antwort[4] == '1';
  anlaufArbeitsplatz = antwort[6] == '1' ? 1 : (antwort[6] == '0' ? 0 : 2);
  anlaufSperre = antwort[8] == '1';
#ifdef TEST_TISCH
  if (testArbeitsplatz >= 0) anlaufArbeitsplatz = testArbeitsplatz;
  if (testSperre >= 0) anlaufSperre = testSperre;
#endif
}

// Der Stand von Home Assistant kam eben ueber die Adern vom Display (seit 1.12.0): uebernehmen.
// Das Display ist dann offenkundig da, und Home Assistant auch (das Display sagt es im Bit 0).
static bool anlaufUeberKabel() {
  noInterrupts();
  const bool da = koppelAnlaufDa;
  const uint8_t b = koppelAnlaufBits;
  const uint32_t wann = koppelAnlaufWann;
  interrupts();
  if (!da || !(b & 1) || (uint32_t)(millis() - wann) > ANLAUF_KABEL_FRISCH_MS) return false;
  const uint8_t ap = (b >> 3) & 3;
  const bool automatik = b & 2, licht = b & 4, sperre = b & 32;
  if (!anlaufHaDa || !anlaufAnzeigeDa || automatik != anlaufAutomatik || licht != anlaufLicht
      || (ap > 1 ? 2 : ap) != anlaufArbeitsplatz || sperre != anlaufSperre) geaendert = true;
  anlaufHaDa = true;
  anlaufAnzeigeDa = true;
  anlaufAutomatik = automatik;
  anlaufLicht = licht;
  anlaufArbeitsplatz = ap > 1 ? 2 : ap;
  anlaufSperre = sperre;
#ifdef TEST_TISCH
  if (testArbeitsplatz >= 0) anlaufArbeitsplatz = testArbeitsplatz;
  if (testSperre >= 0) anlaufSperre = testSperre;
#endif
  return true;
}

// Einmal je Schleifendurchlauf, solange nicht frei ist
static void anlaufPflegen() {
  if (anlaufPhase == A_FREI) return;
  anlaufKabel = anlaufUeberKabel();
  if (anlaufKabel) {
    // nichts fragen: die Frage ueber ein schwaches WLAN haelt die Schleife sekundenlang auf
    if (anlaufPhase == A_START) { anlaufPhaseSetzen(A_NETZ); anlaufNetzSeit = millis() ? millis() : 1; }
  } else {
    if (!wlanDa() || anlaufNurKabel) { anlaufPhaseSetzen(A_START); anlaufNetzSeit = 0; return; }
    if (anlaufPhase == A_START) { anlaufPhaseSetzen(A_NETZ); anlaufNetzSeit = millis() ? millis() : 1; anlaufGefragt = 0; }
    if (!anlaufGefragt || (uint32_t)(millis() - anlaufGefragt) >= ANLAUF_FRAGE_MS) {
      anlaufFragen();
      anlaufGefragt = millis() ? millis() : 1;
      geaendert = true;
    }
  }
  if (!anlaufHaDa) { anlaufPhaseSetzen(A_NETZ); return; }
  if (!anlaufAnzeigeDa) {
    if ((uint32_t)(millis() - anlaufNetzSeit) < ANLAUF_OHNE_ANZEIGE_MS) { anlaufPhaseSetzen(A_NETZ); return; }
    anlaufOhneAnzeige = true;                         // das Display kommt nicht: ohne es weitermachen
  }
  // beide da: passen die Schalter zu dem, was in Home Assistant gilt?
  anlaufGeaendert = false;
  if (!anlaufSchalterStimmen()) { anlaufPhaseSetzen(A_SCHALTER); anlaufStimmtSeit = 0; return; }
  if (!anlaufStimmtSeit) { anlaufStimmtSeit = millis() ? millis() : 1; return; }
  if ((uint32_t)(millis() - anlaufStimmtSeit) < ANLAUF_RUHE_MS) return;
  anlaufFreigeben(anlaufKabel ? "ueber das Display, Schalter passen zu Home Assistant"
                  : (anlaufOhneAnzeige ? "ohne Display" : "alles da, Schalter passen zu Home Assistant"));
}

static void httpBedienen() {
  WiFiClient c = server.available();
  if (!c) return;
  letzteAnfrage = millis();
  stilleInFolge = 0;
  c.setTimeout(40);
  String zeile1 = c.readStringUntil('\n');
  while (c.available()) {
    String z = c.readStringUntil('\n');
    if (z.length() <= 1) break;
  }
  zeile1.trim();
  int l1 = zeile1.indexOf(' ');
  int l2 = zeile1.indexOf(' ', l1 + 1);
  if (l1 < 0 || l2 < 0) { c.stop(); return; }
  String methode = zeile1.substring(0, l1);
  String ziel = zeile1.substring(l1 + 1, l2);
  String pfad = ziel;
  int fz = pfad.indexOf('?');
  if (fz >= 0) pfad = pfad.substring(0, fz);

  if (pfad == "/" || pfad == "/index.html") {
    sende(c, 200, "text/html; charset=utf-8", seite());
  } else if (pfad == "/api/state") {
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/ping") {
    sendeJson(c, 200, "{\"ok\":true,\"typ\":\"box\"}");
  } else if (pfad == "/api/anlauf" && methode == "POST") {
    // von Hand freigeben (falls der Anlauf einmal haengt): ?frei=1
    // den Anlauf von vorn (ohne Neustart): ?neu=1, mit &kabel=1 gilt dafuer nur der Weg ueber das Display
    if (wahr(argWert(ziel, "neu"))) {
      anlaufNurKabel = wahr(argWert(ziel, "kabel"));
      noInterrupts();
      koppelAnlaufDa = false;
      interrupts();
      anlaufHaDa = anlaufAnzeigeDa = anlaufOhneAnzeige = anlaufKabel = false;
      anlaufGefragt = anlaufNetzSeit = anlaufStimmtSeit = 0;
      anlaufHinweis[0] = 0;
      anlaufPhase = A_START;
      anlaufBild(A_START);
      geaendert = true;
      Serial.println("Anlauf: von vorn");
    }
    if (wahr(argWert(ziel, "frei")) && anlaufPhase != A_FREI) anlaufFreigeben("von Hand");
    sendeJson(c, 200, stateJson());
#ifdef TEST_TISCH
  } else if (pfad == "/api/test" && methode == "POST") {
    // nur am Tisch: Eingaenge stellen (?haupt=1&notaus=0&start=0) und vorgeben, was Home Assistant
    // angeblich sagt (?arbeitsplatz=0|1|2&sperre=0|1; -1: wieder die echte Antwort)
    if (argWert(ziel, "haupt").length()) testEingang[0] = wahr(argWert(ziel, "haupt"));
    if (argWert(ziel, "start").length()) testEingang[1] = wahr(argWert(ziel, "start"));
    if (argWert(ziel, "notaus").length()) testEingang[2] = wahr(argWert(ziel, "notaus"));
    if (argWert(ziel, "arbeitsplatz").length()) testArbeitsplatz = (int8_t)argWert(ziel, "arbeitsplatz").toInt();
    if (argWert(ziel, "sperre").length()) testSperre = (int8_t)argWert(ziel, "sperre").toInt();
    if (anlaufPhase != A_FREI) anlaufGefragt = 0;     // gleich neu fragen
    sendeJson(c, 200, stateJson());
#endif
  } else if (pfad.startsWith("/api/led/") && methode == "POST") {
    const String key = pfad.substring(9);
    int8_t treffer = -1;
    for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) if (key == LEUCHTEN[i].key) treffer = (int8_t)i;
    if (key == "alle") {
      // Beide in einem Zug: derselbe Takt und derselbe Nullpunkt. Zwei
      // einzelne Befehle laegen um die Laufzeit einer Anfrage auseinander,
      // und dann blinken sie sichtbar versetzt. Erst lesen, dann stellen.
      const bool an = wahr(argWert(ziel, "an"));
      const long p = taktLesen(ziel);
      const long d = dauerLesen(ziel);
      const bool wechsel = wahr(argWert(ziel, "wechsel"));
      rgbBefehl(ziel, 1);
      rgbBefehl(ziel, 0, "s");
      if (anlaufPhase != A_FREI) {
        for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++)
          ledWunsch[i] = LedWunsch{true, an, p, d, (uint16_t)((wechsel && (i & 1) && p > 1) ? p / 2 : 0)};
      } else {
        noInterrupts();
        const uint32_t ab = millis();
        for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++)
          ledStellen(i, an, p, d, ab, (wechsel && (i & 1) && p > 1) ? (uint16_t)(p / 2) : 0);
        interrupts();
      }
      sendeJson(c, 200, stateJson());
    } else if (treffer < 0) {
      sendeJson(c, 404, "{\"ok\":false,\"fehler\":\"led\"}");
    } else {
      // erst lesen, dann unter der Sperre setzen (keine Strings bei gesperrten Unterbrechungen)
      const bool an = wahr(argWert(ziel, "an"));
      const long p = taktLesen(ziel);
      const long d = dauerLesen(ziel);
      rgbBefehl(ziel, (uint8_t)treffer);
      if (anlaufPhase != A_FREI) ledWunsch[treffer] = LedWunsch{true, an, p, d, 0};
      else {
        noInterrupts();
        ledStellen((uint8_t)treffer, an, p, d, millis(), 0);
        interrupts();
      }
      sendeJson(c, 200, stateJson());
    }
  } else if (pfad == "/api/matrix" && methode == "POST") {
    // modus=aus|eingaenge, text=<Text>[&tempo=<ms>], punkte=<24 Hex-Zeichen>;
    // dazu &dauer=<ms>: danach wieder dunkel
    const String modus = argWert(ziel, "modus");
    const String punkte = argWert(ziel, "punkte");
    const bool hatText = ziel.indexOf("?text=") >= 0 || ziel.indexOf("&text=") >= 0;
    const long d = dauerLesen(ziel);
    const long tempo = argWert(ziel, "tempo").toInt();
    if (tempo > 0) matrixTempo = (uint16_t)constrain(tempo, (long)MATRIX_TEMPO_MIN_MS, (long)MATRIX_TEMPO_MAX_MS);
    if (hatText) {
      urlEntschluesseln(argWert(ziel, "text"), matrixText, sizeof(matrixText));
      matrixStellen(matrixText[0] ? M_TEXT : M_AUS, d);
      sendeJson(c, 200, stateJson());
    } else if (punkte.length() == 24) {
      bool gut = true;
      uint16_t neu[8];
      for (uint8_t y = 0; y < 8 && gut; y++) {
        uint16_t w = 0;
        for (uint8_t i = 0; i < 3; i++) {
          const int h = hexWert(punkte[y * 3 + i]);
          if (h < 0) { gut = false; break; }
          w = (uint16_t)((w << 4) | h);
        }
        neu[y] = w;
      }
      if (gut) {
        memcpy(matrixPunkte, neu, sizeof(matrixPunkte));
        matrixStellen(M_PUNKTE, d);
        sendeJson(c, 200, stateJson());
      } else {
        sendeJson(c, 400, "{\"ok\":false,\"fehler\":\"punkte\"}");
      }
    } else if (modus == "aus") {
      matrixStellen(M_AUS, 0);
      sendeJson(c, 200, stateJson());
    } else if (modus == "eingaenge") {
      matrixStellen(M_EINGAENGE, d);
      sendeJson(c, 200, stateJson());
    } else if (modus == "text" && matrixText[0]) {
      matrixStellen(M_TEXT, d);
      sendeJson(c, 200, stateJson());
    } else if (modus == "punkte") {
      matrixStellen(M_PUNKTE, d);
      sendeJson(c, 200, stateJson());
    } else {
      sendeJson(c, 400, "{\"ok\":false,\"fehler\":\"matrix\"}");
    }
  } else if (pfad == "/api/kopplung" && methode == "POST") {
    if (argWert(ziel, "smbus").length()) koppelSmbus = wahr(argWert(ziel, "smbus"));
    if (argWert(ziel, "pullup").length()) koppelPullup = wahr(argWert(ziel, "pullup"));
    if (argWert(ziel, "an").length()) {
      koppelWunsch = wahr(argWert(ziel, "an")) ? 1 : 0;
      koppelGesperrt = koppelWunsch == 0;             // aus heisst: bis zum naechsten Start aus
    }
    String a = String("{\"ok\":true,\"kopplung\":") + (koppelWunsch == 1 || (koppelWunsch < 0 && koppelAn) ? "true" : "false");
    a += ",\"smbus\":" + String(koppelSmbus ? "true" : "false") + ",\"pullup\":" + String(koppelPullup ? "true" : "false");
    if (koppelAn) a += ",\"icmr3\":" + String((unsigned)R_IIC1->ICMR3);
    else if (koppelWunsch < 0) a += ",\"a4_mv\":" + String(koppelPegelMv(A4)) + ",\"a5_mv\":" + String(koppelPegelMv(A5));
    char hex[16];
    snprintf(hex, sizeof(hex), "%02X%02X%02X%02X%02X%02X", koppelFalsch[0], koppelFalsch[1], koppelFalsch[2], koppelFalsch[3], koppelFalsch[4], koppelFalsch[5]);
    a += ",\"falsch\":\"" + String(hex) + "\",\"falsch_laenge\":" + String(koppelFalschLaenge) + "}";
    sendeJson(c, 200, a);
  } else if (pfad == "/api/anmelden") {
    anmeldungZuletzt = 0;
    anmeldungFruehestens = 0;
    haAnmelden();
    sendeJson(c, 200, stateJson());
  } else if (pfad == "/api/update") {
    const String url = argWert(ziel, "url");
    if (!url.startsWith("http://") || url.length() >= sizeof(updateUrl)) {
      sendeJson(c, 400, "{\"ok\":false,\"fehler\":\"url\"}");
    } else if (updateWunsch) {
      sendeJson(c, 400, "{\"ok\":false,\"fehler\":\"laeuft\"}");
    } else {
      url.toCharArray(updateUrl, sizeof(updateUrl));
      updateWunsch = true;
      updateAb = millis();
      updateStand = "laeuft";
      updateSchritt = "";
      updateCode = 0;
      geaendert = true;                  // gleich melden: das runde Display zeigt dann den Update-Bildschirm
      Serial.print("Update ueber Funk: ");
      Serial.println(updateUrl);
      sendeJson(c, 200, "{\"ok\":true,\"update\":true}");
    }
  } else if (pfad == "/api/neustart") {
    neustartWunsch = true;
    neustartAb = millis();
    sendeJson(c, 200, "{\"ok\":true,\"neustart\":true}");
  } else {
    sendeJson(c, 404, "{\"ok\":false,\"fehler\":\"unbekannt\"}");
  }
  c.flush();
  c.stop();
}

// ------------------------------------------------------- Update ausfuehren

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
  wdScharf = false;                    // das Laden blockiert
  noInterrupts();
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) { LEUCHTEN[i].an = false; LEUCHTEN[i].takt = 0; }
  interrupts();
  if (updateOk("begin", ota.begin(UPDATE_DATEI))
      && updateOk("laden", ota.download(updateUrl, UPDATE_DATEI), true)
      && updateOk("pruefen", ota.verify())
      && updateOk("aufspielen", ota.update(UPDATE_DATEI))) {
    Serial.println("  aufgespielt, warte auf den Neustart");
    Serial.flush();
    delay(15000);
    NVIC_SystemReset();
  }
  Serial.print("Update gescheitert bei ");
  Serial.println(updateSchritt);
  geaendert = true;
  wdFrisch();
  wdScharf = wdWar;
}

// ------------------------------------------------------------------ Wachen

// Verbunden ist nicht erreichbar: fragt drei Minuten niemand etwas, wird die
// Verbindung neu gemacht (Home Assistant fragt regelmaessig und haelt den
// Ereignisstrom offen).
// Kommt die Box selbst noch hinaus? Zum Router oder zu Home Assistant - eines genuegt.
static bool netzGeht() {
  WiFiClient c;
  c.setConnectionTimeout(3000);
  bool ok = c.connect(WiFi.gatewayIP(), 80);
  c.stop();
  wdFrisch();
  if (!ok) { ok = c.connect(HA_HOST, HA_PORT); c.stop(); wdFrisch(); }
  return ok;
}

static void stillePruefen() {
  if (!wlanDa()) return;
  if (!letzteAnfrage) { letzteAnfrage = millis(); return; }
  if (millis() - letzteAnfrage < STILLE_MS) return;
  if (koppelLebt()) return;                           // das Display liest die Box: still weiterlaufen (1.19.0)
  if (millis() < STILLE_NEUSTART_AB_MS) return;
  if (stilleZuletzt && millis() - stilleZuletzt < STILLE_PAUSE_MS) return;
  stilleZuletzt = millis();
  // Geht das Netz, ist nur Home Assistant gerade weg: abwarten, hoechstens eine halbe Stunde.
  if (netzGeht() && millis() - letzteAnfrage < STILLE_LANG_MS) return;
  Serial.println("Niemand fragt mehr und kein Display - die Box startet neu");
  Serial.flush();
  delay(100);
  NVIC_SystemReset();
}

// Verbunden, aber nach einer halben Minute keine Adresse.
static void adressePruefen() {
  static unsigned long ohneAdresse = 0;
  if (!wlanDa() || adresseDa()) { ohneAdresse = 0; return; }
  if (!ohneAdresse) { ohneAdresse = millis(); return; }
  if (millis() - ohneAdresse < 30000) return;
  ohneAdresse = 0;
  if (koppelLebt() || millis() < STILLE_NEUSTART_AB_MS) return;
  Serial.println("Verbunden, aber keine Adresse und kein Display - die Box startet neu");
  Serial.flush();
  delay(100);
  NVIC_SystemReset();
}

// ------------------------------------------------------------------ Ablauf

void setup() {
#ifndef TEST_TISCH
  // Anlauf: beide LEDs bleiben dunkel (seit 1.14.0) - erst Home Assistant stellt sie wieder
  for (uint8_t i = 0; i < 2; i++)
    for (uint8_t k = 0; k < 3; k++) {            // RGB-LEDs: erst aus (HIGH), dann Ausgang - kein Aufblitzen
      digitalWrite(RGB_PINS[i][k], HIGH);
      pinMode(RGB_PINS[i][k], OUTPUT);
      digitalWrite(RGB_PINS[i][k], HIGH);
    }
  nachtRuhe = EEPROM.read(0) == 1;
  if (!nachtRuhe) {                              // bis der Zeitgeber laeuft: Not-Aus pink, Starttaster rot
    digitalWrite(RGB_PINS[1][0], LOW); digitalWrite(RGB_PINS[1][2], LOW);
    digitalWrite(RGB_PINS[0][0], LOW);
  }
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++) pinMode(EINGAENGE[i].pin, INPUT_PULLUP);
#endif
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) { LEUCHTEN[i].an = false; LEUCHTEN[i].live = false; }
#ifndef TEST_TISCH
  for (uint8_t i = 0; i < LEUCHTEN_ANZAHL; i++) LEUCHTEN[i].an = LEUCHTEN[i].live = !nachtRuhe;
#else
  nachtRuhe = EEPROM.read(0) == 1;
#endif

  Serial.begin(115200);
  delay(300);
  Serial.print("\nSchaltbox ");
  Serial.print(VERSION);
  Serial.println(" (UNO R4 WiFi)");
  startGrundLesen();
  matrix.begin();

  // Den Stand beim Einschalten uebernehmen, ohne Ereignis: ein Hauptschalter,
  // der schon an ist, ist kein Druck.
  delay(20);
  for (uint8_t i = 0; i < EINGANG_ANZAHL; i++) {
    Eingang& e = EINGAENGE[i];
#ifdef TEST_TISCH
    e.an = e.roh = testEingang[i];
#else
    e.an = e.roh = digitalRead(e.pin) == LOW;
#endif
    e.rohSeit = e.seit = millis();
    Serial.print("  ");
    Serial.print(e.name);
    Serial.print(" D");
    Serial.print(e.pin);
    Serial.println(e.an ? ": AN" : ": aus");
  }
  if (!taktgeberStarten()) Serial.println("Taktgeber laesst sich nicht starten");
  schleifeBegann = millis();
}

void loop() {
  const uint32_t anfang = millis();
  schleifeBegann = millis();
  wdScharf = true;

  if (wlanDa()) {
    serverSicherstellen();
    // Zuerst und in jedem Durchlauf: hat sich ein Taster geaendert? Dann sofort melden.
    ssePflegen();
    // Anfragen annehmen: alle 60 ms reicht (jede Nachfrage kostet eine Runde zum WLAN-Baustein)
    static uint32_t httpZuletzt = 0;
    if ((uint32_t)(millis() - httpZuletzt) >= 60) {
      httpZuletzt = millis();
      httpBedienen();
    }
    // Anmeldung und die beiden Wachen: einmal je Sekunde
    static uint32_t wachenZuletzt = 0;
    if ((uint32_t)(millis() - wachenZuletzt) >= 1000) {
      wachenZuletzt = millis();
#ifndef TEST_TISCH
      haAnmelden();
#endif
      adressePruefen();
      stillePruefen();
    }
  } else {
    static unsigned long letzterVersuch = 0;
    if (!letzterVersuch || millis() - letzterVersuch > (koppelLebt() ? 60000UL : 20000UL)) {   // mit Display: seltener (der Versuch haelt die Schleife 10 s auf)
      wlanVerbinden();
      letzterVersuch = millis();
    }
  }
  funkPflegen();
  if (koppelNeustart && !neustartWunsch) {            // ueber die Adern bestellt (Display: /box/neustart)
    Serial.println("Neustart ueber das Display bestellt");
    neustartWunsch = true;
    neustartAb = millis();
  }
  // Anlauf: solange nicht frei ist, alle 200 ms nachsehen
  static uint32_t anlaufZuletzt = 0;
  if (anlaufPhase != A_FREI && (uint32_t)(millis() - anlaufZuletzt) >= 200) { anlaufZuletzt = millis(); anlaufPflegen(); }
  matrixZeigen();
  koppelPflegen();
  schleifeMessen(millis() - anfang);

  // 1,5 s Vorlauf: so lange geht die Meldung "Update laeuft" noch hinaus (danach blockiert das Laden)
  if (updateWunsch && millis() - updateAb > 1500) updateFahren();

  if (neustartWunsch && millis() - neustartAb > 500) {
    Serial.flush();
    NVIC_SystemReset();
  }
}
