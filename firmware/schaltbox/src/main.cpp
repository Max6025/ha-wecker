/*
  Schaltbox - Box mit Hauptschalter, Starttaster und Not-Aus
  (seit 5.12.2026 ein Raspberry Pi Pico W, vorher ESP32-S3 N16R8; baut fuer beide)
  ---------------------------------------------------------------------------------
  Drei Eingaenge und zwei Leuchten, alles gegen GND verdrahtet (Max, 5.12.2026):

    GPIO  1   Hauptschalter          Eingang, Schliesser nach GND
    GPIO  2   Starttaster            Eingang, Schliesser nach GND   (Ader orange)
    GPIO 42   Not-Aus                Eingang, Schliesser nach GND
    GPIO 41   LED im Starttaster     Ausgang, HIGH = an
    GPIO 40   LED im Not-Aus         Ausgang, HIGH = an

  Auf einem gewoehnlichen ESP32-DevKit (ESP32-WROOM, env "schaltbox32", seit
  1.3.0) gibt es GPIO 40-48 nicht und GPIO 1 ist die serielle Leitung. Dort:

    GPIO 25   Hauptschalter          GPIO 32   LED im Starttaster
    GPIO 26   Starttaster            GPIO 33   LED im Not-Aus
    GPIO 27   Not-Aus                GPIO  2   blaue LED auf dem Board

  Die blaue LED kann keine Farben: sie brennt, solange ein Eingang anliegt,
  und blinkt, solange das WLAN gesucht wird.

  Auf einem Raspberry Pi Pico W (env "schaltbox-pico", seit 1.4.0, Kern
  arduino-pico):

    GP2 (Stift 4)   Hauptschalter     GP6 (Stift 9)    LED im Starttaster
    GP3 (Stift 5)   Starttaster       GP7 (Stift 10)   LED im Not-Aus
    GP4 (Stift 6)   Not-Aus           GND an Stift 3 und 8 gleich daneben

  Die gruene LED auf dem Pico zeigt dasselbe wie die blaue am ESP32. Der Pico
  oeffnet kein Einrichtungs-WLAN: der Zugang kommt aus dem Bau (secrets.ini)
  oder seriell mit "wifi <ssid> <kennwort>". Einstellungen liegen im LittleFS.
  Die Anmeldung bei Home Assistant laeuft dort ohne eigene Aufgabe, Schritt
  fuer Schritt aus loop() - der Webserver antwortet dazwischen weiter.

  Die Eingaenge haben den internen Pull-up: offen = HIGH = aus, geschlossen =
  LOW = an. Entprellt wird ueber ENTPRELL_MS. Der Rohpegel steht zusaetzlich in
  /api/state ("pegel"), damit sich die Verdrahtung am Geraet pruefen laesst.

  Die LED auf dem ESP selbst (GPIO 48) zeigt die Eingaenge sofort, auch ohne
  Netz: Not-Aus rot, Starttaster gruen, Hauptschalter orange.

  Die Box entscheidet nichts ueber andere Geraete - sie meldet, und Home
  Assistant (Integration "HA Wecker", Geraetetyp "box") macht daraus, was
  passieren soll. Eingaenge und LEDs sind getrennt (seit 1.2.0): kein Eingang
  schaltet von selbst eine LED, auch der Not-Aus nicht.

  Schnittstelle (wie Signalsaeule und Garage)

    GET  /api/state                  Zustand als JSON, "typ":"box"
    GET  /api/ping                   {"ok":true}
    GET  :8081/api/events            Ereignisstrom (SSE), bei jeder Aenderung
    POST /api/led/<start|nothalt>?an=1|0[&blinken=<ms>]
                                     LED an/aus, mit "blinken" im Takt
                                     (Periode in ms, halb an, halb aus)
    POST /api/anmelden               sich sofort bei Home Assistant anmelden
    POST /api/neustart               neu starten (Antwort zuerst)
    POST /api/wifi?ssid=..&pass=..   WLAN-Zugang speichern, Neustart

  Sie meldet sich selbst in Home Assistant an (Konfigurationsablauf der
  Integration ueber die REST-Schnittstelle, Schritt "box") und zieht ihre
  Adresse dort nach, wenn der Router ihr eine neue gibt.

  Seriell (USB, 115200): state | scan | wifi <ssid> <kennwort> | neustart
*/
#ifdef BROWNOUT_AUS
#include "soc/soc.h"
#include "soc/rtc_cntl_reg.h"
#endif
#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#ifdef ARDUINO_ARCH_RP2040
#define PICO 1
#include <LEAmDNS.h>
#include <LittleFS.h>
// Ersatz fuer "Preferences" des ESP32: je Schluessel eine kleine Datei
class Preferences {
 public:
  bool begin(const char*, bool) { return LittleFS.begin(); }
  String getString(const char* k, const char* d) {
    File f = LittleFS.open(String("/") + k, "r");
    if (!f) return d;
    String s = f.readString();
    f.close();
    return s;
  }
  void putString(const char* k, const String& v) {
    File f = LittleFS.open(String("/") + k, "w");
    if (!f) return;
    f.print(v);
    f.close();
  }
  uint32_t getUInt(const char* k, uint32_t d) {
    String s = getString(k, "");
    return s.length() ? strtoul(s.c_str(), nullptr, 10) : d;
  }
  void putUInt(const char* k, uint32_t v) { putString(k, String(v)); }
};
#else
#define PICO 0
#include <HTTPClient.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <esp_system.h>
#endif

#if __has_include("zugang.h")
#include "zugang.h"       // aus secrets.ini, siehe zugang.py
#endif
#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif
#ifndef WIFI_PASS
#define WIFI_PASS ""
#endif
#ifndef HA_HOST
#define HA_HOST ""
#endif
#ifndef HA_PORT
#define HA_PORT 8123
#endif
#ifndef HA_TOKEN
#define HA_TOKEN ""
#endif

static const char* VERSION  = "1.4.2";
static const char* HOSTNAME = "schaltbox";
static const char* NAME     = "Schaltbox";
static const uint16_t SSE_PORT = 8081;
static const uint32_t ENTPRELL_MS = 30;
static const uint16_t TAKT_MIN_MS = 100;
static const uint16_t TAKT_MAX_MS = 60000;
#if PICO
static const char* BOARD = "Raspberry Pi Pico W";
#elif CONFIG_IDF_TARGET_ESP32S3
static const char* BOARD = "ESP32-S3";
#else
static const char* BOARD = "ESP32";
#endif
#if PICO
static const int PIN_RGB = LED_BUILTIN;          // gruene LED (haengt am Funkchip), nur an/aus
static const int PIN_HAUPT = 2, PIN_START = 3, PIN_NOTHALT = 4;
static const int PIN_LED_START = 6, PIN_LED_NOTHALT = 7;
#elif CONFIG_IDF_TARGET_ESP32S3
static const int PIN_RGB = 48;                   // Zustands-LED auf dem DevKit (RGB)
static const int PIN_HAUPT = 1, PIN_START = 2, PIN_NOTHALT = 42;
static const int PIN_LED_START = 41, PIN_LED_NOTHALT = 40;
#else                                            // ESP32-DevKit (WROOM)
static const int PIN_RGB = 2;                    // blaue LED, nur an/aus
static const int PIN_HAUPT = 25, PIN_START = 26, PIN_NOTHALT = 27;
static const int PIN_LED_START = 32, PIN_LED_NOTHALT = 33;
#endif

// --------------------------------------------------------------- Eingaenge

struct Eingang {
  const char* key;
  const char* name;
  int gpio;
  bool an;            // entprellt: Kontakt geschlossen
  bool roh;
  uint32_t rohSeit;
  uint32_t seit;      // millis() der letzten Aenderung
  uint32_t zaehler;   // wie oft "an" seit dem Start
};

static Eingang EINGAENGE[] = {
  {"hauptschalter", "Hauptschalter", PIN_HAUPT,  false, false, 0, 0, 0},
  {"start",         "Starttaster",   PIN_START,  false, false, 0, 0, 0},
  {"nothalt",       "Not-Aus",       PIN_NOTHALT, false, false, 0, 0, 0},
};
static const size_t EINGANG_ANZAHL = sizeof(EINGAENGE) / sizeof(EINGAENGE[0]);
static const size_t IDX_NOTHALT = 2;

// ------------------------------------------------------------------ Leuchten

struct Leuchte {
  const char* key;
  const char* name;
  int gpio;
  bool an;            // gewuenscht (logisch)
  uint16_t takt;      // Periode in ms, 0 = dauerhaft
  uint32_t ab;        // ab wann der Takt zaehlt
  bool live;          // was gerade am Pin steht
};

static Leuchte LEUCHTEN[] = {
  {"start",   "LED Starttaster", PIN_LED_START, false, 0, 0, false},
  {"nothalt", "LED Not-Aus",     PIN_LED_NOTHALT, false, 0, 0, false},
};
static const size_t LEUCHTEN_ANZAHL = sizeof(LEUCHTEN) / sizeof(LEUCHTEN[0]);
static const size_t IDX_LED_NOTHALT = 1;

static bool geaendert = false;            // fuer den Ereignisstrom

static bool imTakt(uint16_t takt, uint32_t ab) {
  if (!takt) return true;
  return ((millis() - ab) % takt) < (takt / 2u);
}

static void leuchtenStellen() {
  for (size_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    Leuchte& l = LEUCHTEN[i];
    bool soll = l.an && imTakt(l.takt, l.ab);
    if (soll != l.live) {
      l.live = soll;
      digitalWrite(l.gpio, soll ? HIGH : LOW);
    }
  }
}

static void eingaengeLesen() {
  const uint32_t jetzt = millis();
  for (size_t i = 0; i < EINGANG_ANZAHL; i++) {
    Eingang& e = EINGAENGE[i];
    const bool roh = digitalRead(e.gpio) == LOW;      // Schliesser nach GND
    if (roh != e.roh) {
      e.roh = roh;
      e.rohSeit = jetzt;
    } else if (roh != e.an && jetzt - e.rohSeit >= ENTPRELL_MS) {
      e.an = roh;
      e.seit = jetzt;
      if (roh) e.zaehler++;
      geaendert = true;
      Serial.printf("%s (GPIO %d): %s\n", e.name, e.gpio, roh ? "AN" : "aus");
    }
  }
}

// ----------------------------------------------------------------- Start

static uint32_t startZaehler = 0;
static const char* startGrund = "unbekannt";

#if PICO
static const char* resetGrundText(RP2040::resetReason_t r) {
  switch (r) {
    case RP2040::PWRON_RESET:   return "Einschalten";
    case RP2040::RUN_PIN_RESET: return "Reset-Taste";
    case RP2040::SOFT_RESET:    return "Software";
    case RP2040::WDT_RESET:     return "Watchdog";
    default:                    return "unbekannt";
  }
}
#else
static const char* resetGrundText(esp_reset_reason_t r) {
  switch (r) {
    case ESP_RST_POWERON:   return "Einschalten";
    case ESP_RST_SW:        return "Software";
    case ESP_RST_PANIC:     return "Absturz";
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:       return "Watchdog";
    case ESP_RST_BROWNOUT:  return "Unterspannung";
    case ESP_RST_EXT:       return "Reset-Taste";
    default:                return "unbekannt";
  }
}
#endif

// ------------------------------------------------------------------ WLAN

static Preferences prefs;
static WebServer server(80);
static WiFiServer sseServer(SSE_PORT);
static String wifiSsid, wifiPass;
static bool apModus = false;
static uint32_t wifiVersuchSeit = 0;
static uint32_t verbundenSeit = 0;        // 0 = nicht verbunden
static uint16_t wifiVerbindungen = 0;
static int wifiLetzterGrund = 0;

#if !PICO && CONFIG_IDF_TARGET_ESP32S3
static void rgb(uint8_t r, uint8_t g, uint8_t b) { neopixelWrite(PIN_RGB, r, g, b); }
#else
// eine Farbe: an bei allem, was auf dem S3 hell leuchtet (Eingang, Einrichtung, Suche)
static void rgb(uint8_t r, uint8_t g, uint8_t b) {
  pinMode(PIN_RGB, OUTPUT);
  digitalWrite(PIN_RGB, (r >= 20 || g >= 20 || b >= 20) ? HIGH : LOW);
}
#endif

static void wifiLaden() {
  prefs.begin("schaltbox", false);
  wifiSsid = prefs.getString("ssid", "");
  wifiPass = prefs.getString("pass", "");
  if (wifiSsid.isEmpty() && strlen(WIFI_SSID) > 0) {
    wifiSsid = WIFI_SSID;
    wifiPass = WIFI_PASS;
    prefs.putString("ssid", wifiSsid);
    prefs.putString("pass", wifiPass);
    Serial.println("WLAN-Zugang aus dem Bau uebernommen");
  }
}

#if PICO
static void apStarten() {}          // kein Einrichtungs-WLAN auf dem Pico, siehe Kopf

static void wifiVerbinden() {
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(HOSTNAME);
  if (wifiSsid.isEmpty()) {
    Serial.println("Kein WLAN-Zugang gespeichert - seriell: wifi <ssid> <kennwort>");
    return;
  }
  Serial.printf("WLAN %s ...\n", wifiSsid.c_str());
  // Blockierend, hoechstens 15 s: der Aufbau ohne Warten (beginNoBlock) kam
  // am Geraet nie zustande (5.12.2026, 40 min ohne Verbindung trotz -58 dBm).
  WiFi.setTimeout(15000);
  const int st = WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
  Serial.printf("WLAN-Stand nach dem Versuch: %d\n", st);
  wifiVersuchSeit = millis();
}
#else
static void apStarten() {
  // Ohne erreichbares WLAN oeffnet die Box ein eigenes zum Einrichten. Daneben
  // wird weiter versucht, ins Heimnetz zu kommen (AP+STA) - ein Router, der
  // nur neu startet, soll sie nicht dauerhaft aussperren.
  apModus = true;
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP("Schaltbox-Setup");
  Serial.printf("Einrichtungs-WLAN 'Schaltbox-Setup' offen, Seite: http://%s/\n",
                WiFi.softAPIP().toString().c_str());
}

static void wifiEreignis(WiFiEvent_t ev, WiFiEventInfo_t info) {
  if (ev == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
    wifiLetzterGrund = (int)info.wifi_sta_disconnected.reason;
    Serial.printf("WLAN getrennt, Grund %d\n", wifiLetzterGrund);
  }
}

static void wifiVerbinden() {
  WiFi.onEvent(wifiEreignis);
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(HOSTNAME);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
#ifdef SENDELEISTUNG_KLEIN
  WiFi.setTxPower(WIFI_POWER_8_5dBm);            // schwache Versorgung: weniger Stromspitzen
#endif
  if (wifiSsid.isEmpty()) {
    Serial.println("Kein WLAN-Zugang gespeichert");
    apStarten();
    return;
  }
  Serial.printf("WLAN %s ...\n", wifiSsid.c_str());
  WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
  wifiVersuchSeit = millis();
}
#endif

static void wifiScan() {
  int n = WiFi.scanNetworks();
  Serial.printf("WLAN-Scan: %d Netze\n", n);
  for (int i = 0; i < n && i < 20; i++)
    Serial.printf("  %-24s %4d dBm  Kanal %2d\n", String(WiFi.SSID(i)).c_str(), (int)WiFi.RSSI(i), WiFi.channel(i));
  WiFi.scanDelete();
}

// ------------------------------------------------- Anmeldung bei Home Assistant

static bool anmeldungOk = false;
static String anmeldungText = "noch nicht versucht";
static uint32_t anmeldungNaechste = 0;     // millis(), 0 = sofort
static String angemeldeteIp;
static bool anmeldungWunsch = false;

static String jsonWert(const String& quelle, const char* name) {
  String such = String("\"") + name + "\":\"";
  int p = quelle.indexOf(such);
  if (p < 0) return "";
  p += such.length();
  int e = quelle.indexOf('"', p);
  return e < 0 ? "" : quelle.substring(p, e);
}

#if PICO
// Ohne eigene Aufgabe: jede der drei Anfragen wird abgeschickt, und loop()
// sammelt die Antwort ein, waehrend der Webserver weiter bedient wird - Home
// Assistant fragt die Box mitten in der Anmeldung selbst ab.
static WiFiClient haKlient;
static int haSchritt = 0;                  // 0 = ruht, 1..3 = wartet auf Antwort
static String haAntwort, haFlow, haIp;
static uint32_t haSeit = 0;

static void haFertig(bool ok, const String& text) {
  haKlient.stop();
  haSchritt = 0;
  anmeldungOk = ok;
  anmeldungText = text;
  if (ok) angemeldeteIp = haIp;
  Serial.printf("Anmeldung: %s\n", anmeldungText.c_str());
  anmeldungNaechste = millis() + (ok ? 24UL * 3600UL * 1000UL : 60000UL);
  geaendert = true;
}

static void haSenden(int schritt, const String& pfad, const String& rumpf) {
  haKlient.stop();
  haKlient.setTimeout(3000);
  if (!haKlient.connect(HA_HOST, HA_PORT)) return haFertig(false, "Home Assistant nicht erreichbar (0)");
  haKlient.print("POST " + pfad + " HTTP/1.1\r\nHost: " + String(HA_HOST) + "\r\nAuthorization: Bearer "
                 + String(HA_TOKEN) + "\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                 + String(rumpf.length()) + "\r\n\r\n" + rumpf);
  haAntwort = "";
  haSeit = millis();
  haSchritt = schritt;
}

static void anmeldungPflegen() {
  if (haSchritt == 0) {
    static uint32_t zuletzt = 0;
    if (millis() - zuletzt < 500) return;
    zuletzt = millis();
    if (WiFi.status() != WL_CONNECTED) return;
    const bool faellig = anmeldungWunsch
        || (!anmeldungOk && (long)(millis() - anmeldungNaechste) >= 0)
        || (anmeldungOk && angemeldeteIp != WiFi.localIP().toString())
        || (anmeldungOk && (long)(millis() - anmeldungNaechste) >= 0);
    if (!faellig) return;
    anmeldungWunsch = false;
    if (!strlen(HA_HOST) || !strlen(HA_TOKEN)) return haFertig(false, "kein Home Assistant eingetragen");
    haIp = WiFi.localIP().toString();
    haSenden(1, "/api/config/config_entries/flow", "{\"handler\":\"ha_wecker\"}");
    return;
  }
  while (haKlient.available() && haAntwort.length() < 6000) haAntwort += (char)haKlient.read();
  if (haKlient.connected() && haAntwort.length() < 6000) {
    if (millis() - haSeit > 12000) haFertig(false, "Home Assistant antwortet nicht (Schritt " + String(haSchritt) + ")");
    return;
  }
  const int code = haAntwort.startsWith("HTTP/1.") ? haAntwort.substring(9, 12).toInt() : 0;
  if (haSchritt == 1) {
    if (code != 200) return haFertig(false, code == 401 ? "Token abgelehnt (401)" : "Home Assistant nicht erreichbar (" + String(code) + ")");
    haFlow = jsonWert(haAntwort, "flow_id");
    if (haFlow.isEmpty()) return haFertig(false, "keine flow_id in der Antwort");
    haSenden(2, "/api/config/config_entries/flow/" + haFlow, "{\"next_step_id\":\"box\"}");
  } else if (haSchritt == 2) {
    if (code != 200 || haAntwort.indexOf("\"step_id\":\"box\"") < 0)
      return haFertig(false, "HA Wecker kennt keine Schaltbox (Antwort " + String(code) + ") - Integration aktualisieren");
    haSenden(3, "/api/config/config_entries/flow/" + haFlow, "{\"name\":\"Schaltbox\",\"host\":\"" + haIp + "\"}");
  } else {
    const bool neu = haAntwort.indexOf("\"type\":\"create_entry\"") >= 0;
    const bool schon = haAntwort.indexOf("already_configured") >= 0;
    if (code == 200 && (neu || schon)) haFertig(true, haIp + (neu ? " - Geraet neu angelegt" : " - Adresse steht"));
    else haFertig(false, "abgelehnt (" + String(code) + ")");
  }
}
#else
static bool haPost(HTTPClient& http, const String& pfad, const String& rumpf, String& antwort, int& code) {
  String url = String("http://") + HA_HOST + ":" + String(HA_PORT) + pfad;
  http.setConnectTimeout(4000);
  http.setTimeout(8000);
  if (!http.begin(url)) { code = 0; return false; }
  http.addHeader("Authorization", String("Bearer ") + HA_TOKEN);
  http.addHeader("Content-Type", "application/json");
  code = http.POST(rumpf);
  antwort = code > 0 ? http.getString() : String();
  http.end();
  return code == 200;
}


// Drei Schritte: Ablauf starten, Geraetetyp "box" waehlen, Name und Adresse
// schicken. Kennt Home Assistant die Box schon, zieht es nur die Adresse nach.
// Waehrenddessen fragt Home Assistant die Box ab (prueft, ob unter der
// Adresse wirklich eine antwortet) - der Webserver laeuft in einer eigenen
// Aufgabe weiter, darum blockiert das hier nichts.
static void haAnmelden() {
  if (!strlen(HA_HOST) || !strlen(HA_TOKEN)) { anmeldungText = "kein Home Assistant eingetragen"; return; }
  const String ip = WiFi.localIP().toString();
  HTTPClient http;
  String antwort;
  int code = 0;
  if (!haPost(http, "/api/config/config_entries/flow", "{\"handler\":\"ha_wecker\"}", antwort, code)) {
    anmeldungOk = false;
    anmeldungText = code == 401 ? "Token abgelehnt (401)" : "Home Assistant nicht erreichbar (" + String(code) + ")";
    return;
  }
  const String flow = jsonWert(antwort, "flow_id");
  if (flow.isEmpty()) { anmeldungOk = false; anmeldungText = "keine flow_id in der Antwort"; return; }
  const String pfad = "/api/config/config_entries/flow/" + flow;
  if (!haPost(http, pfad, "{\"next_step_id\":\"box\"}", antwort, code)
      || antwort.indexOf("\"step_id\":\"box\"") < 0) {
    anmeldungOk = false;
    anmeldungText = "HA Wecker kennt keine Schaltbox (Antwort " + String(code) + ") - Integration aktualisieren";
    return;
  }
  haPost(http, pfad, "{\"name\":\"Schaltbox\",\"host\":\"" + ip + "\"}", antwort, code);
  const bool neu = antwort.indexOf("\"type\":\"create_entry\"") >= 0;
  const bool schon = antwort.indexOf("already_configured") >= 0;
  anmeldungOk = code == 200 && (neu || schon);
  if (anmeldungOk) {
    angemeldeteIp = ip;
    anmeldungText = ip + (neu ? " - Geraet neu angelegt" : " - Adresse steht");
  } else {
    anmeldungText = "abgelehnt (" + String(code) + "): " + antwort.substring(0, 70);
  }
}

// Die Anmeldung blockiert bis zu einigen Sekunden und Home Assistant fragt
// dabei zurueck - darum laeuft sie in einer eigenen Aufgabe, nicht in loop().
static void anmeldeAufgabe(void*) {
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(500));
    if (WiFi.status() != WL_CONNECTED) continue;
    const bool faellig = anmeldungWunsch
        || (!anmeldungOk && (long)(millis() - anmeldungNaechste) >= 0)
        || (anmeldungOk && angemeldeteIp != WiFi.localIP().toString())
        || (anmeldungOk && (long)(millis() - anmeldungNaechste) >= 0);
    if (!faellig) continue;
    anmeldungWunsch = false;
    haAnmelden();
    Serial.printf("Anmeldung: %s\n", anmeldungText.c_str());
    // Gelungen: einmal am Tag wieder. Misslungen: in einer Minute noch einmal.
    anmeldungNaechste = millis() + (anmeldungOk ? 24UL * 3600UL * 1000UL : 60000UL);
    geaendert = true;
  }
}
#endif

// ------------------------------------------------------------------- JSON

static String stateJson() {
  String s;
  s.reserve(1100);
  s += "{\"name\":\"" + String(NAME) + "\",\"typ\":\"box\",\"version\":\"" + String(VERSION) + "\"";
  s += ",\"board\":\"" + String(BOARD) + "\"";
  s += ",\"mac\":\"" + WiFi.macAddress() + "\"";
  s += ",\"ip\":\"" + WiFi.localIP().toString() + "\"";
  s += ",\"rssi\":" + String(WiFi.RSSI());
  s += ",\"uptime_s\":" + String(millis() / 1000);
  s += ",\"events_port\":" + String(SSE_PORT);
  s += ",\"led_alle\":true";
  s += ",\"start_grund\":\"" + String(startGrund) + "\",\"starts\":" + String(startZaehler);
  s += ",\"wlan_verbindungen\":" + String(wifiVerbindungen);
  s += ",\"wlan_grund\":" + String(wifiLetzterGrund);
  s += ",\"ha_anmeldung\":{\"ok\":" + String(anmeldungOk ? "true" : "false") + ",\"text\":\"" + anmeldungText + "\"}";
  for (size_t i = 0; i < EINGANG_ANZAHL; i++)
    s += ",\"" + String(EINGAENGE[i].key) + "\":" + String(EINGAENGE[i].an ? "true" : "false");
  s += ",\"eingaenge\":[";
  const uint32_t jetzt = millis();
  for (size_t i = 0; i < EINGANG_ANZAHL; i++) {
    const Eingang& e = EINGAENGE[i];
    if (i) s += ",";
    s += "{\"key\":\"" + String(e.key) + "\",\"name\":\"" + String(e.name) + "\",\"gpio\":" + String(e.gpio);
    s += ",\"an\":" + String(e.an ? "true" : "false");
    s += ",\"pegel\":" + String(digitalRead(e.gpio));
    s += ",\"seit_s\":" + String((jetzt - e.seit) / 1000);
    s += ",\"zaehler\":" + String(e.zaehler) + "}";
  }
  s += "],\"leds\":[";
  for (size_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    const Leuchte& l = LEUCHTEN[i];
    if (i) s += ",";
    s += "{\"key\":\"" + String(l.key) + "\",\"name\":\"" + String(l.name) + "\",\"gpio\":" + String(l.gpio);
    s += ",\"an\":" + String(l.an ? "true" : "false");
    s += ",\"live\":" + String(l.live ? "true" : "false");
    s += ",\"takt_ms\":" + String(l.an ? l.takt : 0) + "}";
  }
  s += "]}";
  return s;
}

// ------------------------------------------------------------------- HTTP

static void sendeJson(int code, const String& body) {
  server.sendHeader("Cache-Control", "no-store");
  server.send(code, "application/json; charset=utf-8", body);
}

static bool wahr(const String& v) {
  return v == "1" || v.equalsIgnoreCase("true") || v.equalsIgnoreCase("on") || v.equalsIgnoreCase("an");
}

static void handleLed() {
  const String key = server.uri().substring(String("/api/led/").length());
  if (key == "alle") {
    // beide in einem Zug: derselbe Takt, derselbe Nullpunkt (wie am R4, 1.5.4)
    const bool an = wahr(server.arg("an"));
    long p = server.arg("blinken").toInt();
    if (p > 1 && p < TAKT_MIN_MS) p = TAKT_MIN_MS;
    if (p > TAKT_MAX_MS) p = TAKT_MAX_MS;
    const uint32_t ab = millis();
    for (size_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
      LEUCHTEN[i].an = an;
      LEUCHTEN[i].takt = (an && p > 1) ? (uint16_t)p : 0;
      LEUCHTEN[i].ab = ab;
    }
    geaendert = true;
    leuchtenStellen();
    return sendeJson(200, stateJson());
  }
  for (size_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    Leuchte& l = LEUCHTEN[i];
    if (key != l.key) continue;
    const bool an = wahr(server.arg("an"));
    long p = server.arg("blinken").toInt();
    if (p > 1 && p < TAKT_MIN_MS) p = TAKT_MIN_MS;
    if (p > TAKT_MAX_MS) p = TAKT_MAX_MS;
    l.an = an;
    l.takt = (an && p > 1) ? (uint16_t)p : 0;
    l.ab = millis();
    geaendert = true;
    leuchtenStellen();
    return sendeJson(200, stateJson());
  }
  sendeJson(404, "{\"ok\":false,\"fehler\":\"led\"}");
}

static void handleSeite() {
  String h;
  h.reserve(2200);
  h += "<!doctype html><html lang=de><meta charset=utf-8><meta name=viewport content='width=device-width'>"
       "<title>Schaltbox</title><style>body{font-family:sans-serif;background:#0b0e13;color:#eee;margin:2em}"
       "h1{font-weight:300;color:#5eead4}td,th{padding:.4em 1em;text-align:left;border-bottom:1px solid #333}"
       "button{background:#5eead4;border:0;padding:.4em 1em;border-radius:4px;margin:.2em}"
       "input{padding:.4em;background:#1a1f28;color:#eee;border:1px solid #444}</style>";
  h += "<h1>Schaltbox</h1><p>Version " + String(VERSION) + " &middot; " + WiFi.localIP().toString()
       + " &middot; " + String(WiFi.RSSI()) + " dBm &middot; HA: " + anmeldungText + "</p><table>";
  for (size_t i = 0; i < EINGANG_ANZAHL; i++)
    h += "<tr><td>" + String(EINGAENGE[i].name) + "</td><td>GPIO " + String(EINGAENGE[i].gpio)
         + "</td><td><b>" + String(EINGAENGE[i].an ? "AN" : "aus") + "</b></td></tr>";
  for (size_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    const String k = LEUCHTEN[i].key;
    h += "<tr><td>" + String(LEUCHTEN[i].name) + "</td><td>GPIO " + String(LEUCHTEN[i].gpio) + "</td><td>"
         + String(LEUCHTEN[i].an ? (LEUCHTEN[i].takt ? "blinkt" : "an") : "aus")
         + " <button onclick=\"f('/api/led/" + k + "?an=1')\">an</button>"
           "<button onclick=\"f('/api/led/" + k + "?an=1&blinken=600')\">blinken</button>"
           "<button onclick=\"f('/api/led/" + k + "?an=0')\">aus</button></td></tr>";
  }
  h += "</table>";
  if (apModus) h += "<p style='color:#5eead4'>Einrichtung: WLAN-Zugang eintragen, die Box startet dann neu.</p>";
  h += "<h3>WLAN</h3><form method=post action='/api/wifi'>SSID <input name=ssid value='" + wifiSsid + "'> "
       "Kennwort <input name=pass type=password> <button>speichern</button></form>"
       "<script>function f(u){fetch(u,{method:'POST'}).then(()=>location.reload())}</script></html>";
  server.send(200, "text/html; charset=utf-8", h);
}

static bool neustartWunsch = false;

static void httpStarten() {
  server.on("/", HTTP_GET, handleSeite);
  server.on("/api/state", HTTP_GET, []() { sendeJson(200, stateJson()); });
  server.on("/api/ping", HTTP_GET, []() { sendeJson(200, "{\"ok\":true,\"typ\":\"box\"}"); });
  server.on("/api/anmelden", HTTP_POST, []() { anmeldungWunsch = true; sendeJson(200, stateJson()); });
  server.on("/api/neustart", HTTP_POST, []() { neustartWunsch = true; sendeJson(200, "{\"ok\":true}"); });
  server.on("/api/wifi", HTTP_POST, []() {
    if (!server.hasArg("ssid")) return sendeJson(400, "{\"ok\":false,\"fehler\":\"ssid\"}");
    prefs.putString("ssid", server.arg("ssid"));
    prefs.putString("pass", server.arg("pass"));
    neustartWunsch = true;
    sendeJson(200, "{\"ok\":true,\"neustart\":true}");
  });
  server.onNotFound([]() {
    if (server.method() == HTTP_POST && server.uri().startsWith("/api/led/")) return handleLed();
    sendeJson(404, "{\"ok\":false,\"fehler\":\"unbekannt\"}");
  });
  server.begin();
  sseServer.begin();
  sseServer.setNoDelay(true);
}

// --------------------------------------------------- Ereignisstrom (SSE)

static const size_t SSE_MAX = 4;
static WiFiClient sseKlienten[SSE_MAX];
static uint32_t sseZuletzt = 0;

static void ssePflegen() {
  WiFiClient neu = sseServer.accept();
  if (neu) {
    uint32_t t0 = millis();
    while (neu.connected() && millis() - t0 < 500) {
      if (neu.available()) {
        String zeile = neu.readStringUntil('\n');
        if (zeile == "\r" || zeile.isEmpty()) break;
      } else {
        delay(1);
      }
    }
    size_t platz = SSE_MAX;
    for (size_t i = 0; i < SSE_MAX; i++)
      if (!sseKlienten[i] || !sseKlienten[i].connected()) { platz = i; break; }
    if (platz == SSE_MAX) {
      neu.print("HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n");
      neu.stop();
    } else {
      neu.setNoDelay(true);
      neu.print("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n"
                "Connection: keep-alive\r\n\r\nretry: 3000\n\n");
      neu.print("data: " + stateJson() + "\n\n");
      sseKlienten[platz] = neu;
    }
  }
  if (geaendert) {
    geaendert = false;
    const String frame = "data: " + stateJson() + "\n\n";
    for (size_t i = 0; i < SSE_MAX; i++) {
      if (!sseKlienten[i]) continue;
      if (!sseKlienten[i].connected()) { sseKlienten[i].stop(); continue; }
      sseKlienten[i].print(frame);
    }
    sseZuletzt = millis();
  } else if (millis() - sseZuletzt > 15000) {
    for (size_t i = 0; i < SSE_MAX; i++)
      if (sseKlienten[i] && sseKlienten[i].connected()) sseKlienten[i].print(": ping\n\n");
    sseZuletzt = millis();
  }
}

// ----------------------------------------------------------------- Takte

static void wifiPflegen() {
  const bool verbunden = WiFi.status() == WL_CONNECTED;
  if (verbunden && !verbundenSeit) {
    verbundenSeit = millis() ? millis() : 1;
    wifiVerbindungen++;
    Serial.printf("WLAN verbunden: %s, %d dBm  (http://%s.local/)\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI(), HOSTNAME);
    MDNS.end();
    if (MDNS.begin(HOSTNAME)) {
      MDNS.addService("http", "tcp", 80);
      MDNS.addService("ha-wecker", "tcp", 80);
      MDNS.addServiceTxt("ha-wecker", "tcp", "typ", "box");
    }
#if !PICO
    if (apModus) {              // das Heimnetz ist da: Einrichtungs-WLAN schliessen
      apModus = false;
      WiFi.softAPdisconnect(true);
      WiFi.mode(WIFI_STA);
    }
#endif
    anmeldungNaechste = millis() + 3000;     // kurz warten, dann anmelden
    geaendert = true;
  }
  if (!verbunden && verbundenSeit) {
    verbundenSeit = 0;
    wifiVersuchSeit = millis();
  }
#if PICO
  // der Pico verbindet sich nicht von selbst neu: alle 30 s wieder versuchen (blockiert bis 15 s)
  if (!verbunden && !wifiSsid.isEmpty() && millis() - wifiVersuchSeit > 30000) {
    WiFi.disconnect();
    const int st = WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
    Serial.printf("WLAN neu versucht, Stand %d\n", st);
    wifiVersuchSeit = millis();
  }
  MDNS.update();
#else
  // 45 s ohne Heimnetz: zusaetzlich das Einrichtungs-WLAN oeffnen
  if (!verbunden && !apModus && millis() - wifiVersuchSeit > 45000) apStarten();
#endif
}

// Die LED auf dem ESP zeigt zuerst die Eingaenge - sofort und unabhaengig von
// WLAN und Home Assistant (Max, 5.12.2026): Not-Aus rot, Starttaster gruen,
// Hauptschalter orange. Liegt nichts an, zeigt sie leise den Netzzustand.
static void rgbPflegen() {
  static uint32_t zuletzt = 0;
  static bool phase = false;
  static uint32_t farbeAlt = 0xFFFFFFFF;
  if (millis() - zuletzt >= 500) { zuletzt = millis(); phase = !phase; }
  uint8_t r = 0, g = 0, b = 0;
  if (EINGAENGE[IDX_NOTHALT].an)        { r = 60; }                    // Not-Aus: rot
  else if (EINGAENGE[1].an)             { g = 60; }                    // Starttaster: gruen
  else if (EINGAENGE[0].an)             { r = 60; g = 22; }            // Hauptschalter: orange
  else if (WiFi.status() == WL_CONNECTED) { if (anmeldungOk) g = 3; else b = 6; }  // leise: alles gut / HA fehlt
  else if (apModus)                     { if (phase) r = 20; else b = 30; }        // Einrichtung
  else                                  { b = phase ? 30 : 0; }                    // sucht das WLAN
  const uint32_t farbe = ((uint32_t)r << 16) | ((uint32_t)g << 8) | b;
  if (farbe != farbeAlt) { farbeAlt = farbe; rgb(r, g, b); }
}

static void seriellPflegen() {
  static String zeile;
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      zeile.trim();
      if (zeile == "state") Serial.println(stateJson());
      else if (zeile == "scan") wifiScan();
      else if (zeile == "neustart") neustartWunsch = true;
      else if (zeile.startsWith("wifi ")) {
        int sp = zeile.indexOf(' ', 5);
        prefs.putString("ssid", sp > 0 ? zeile.substring(5, sp) : zeile.substring(5));
        prefs.putString("pass", sp > 0 ? zeile.substring(sp + 1) : "");
        neustartWunsch = true;
      } else if (!zeile.isEmpty()) Serial.println("Befehle: state | scan | wifi <ssid> <kennwort> | neustart");
      zeile = "";
    } else if (zeile.length() < 200) zeile += c;
  }
}

// ----------------------------------------------------------------- Start

void setup() {
#ifdef BROWNOUT_AUS
  WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0);     // nur zur Diagnose: Unterspannungswaechter aus
#endif
  for (size_t i = 0; i < LEUCHTEN_ANZAHL; i++) {
    digitalWrite(LEUCHTEN[i].gpio, LOW);
    pinMode(LEUCHTEN[i].gpio, OUTPUT);
    digitalWrite(LEUCHTEN[i].gpio, LOW);
  }
  for (size_t i = 0; i < EINGANG_ANZAHL; i++) pinMode(EINGAENGE[i].gpio, INPUT_PULLUP);

  Serial.begin(115200);
  delay(400);
  Serial.printf("\nSchaltbox %s\n", VERSION);

  // Den Stand beim Einschalten gleich uebernehmen, ohne die Entprellzeit:
  // ein Hauptschalter, der schon an ist, ist kein Ereignis.
  delay(20);
  for (size_t i = 0; i < EINGANG_ANZAHL; i++) {
    Eingang& e = EINGAENGE[i];
    e.an = e.roh = digitalRead(e.gpio) == LOW;
    e.rohSeit = e.seit = millis();
    Serial.printf("  %-14s GPIO %2d: %s\n", e.name, e.gpio, e.an ? "AN" : "aus");
  }

  rgb(0, 0, 30);
  wifiLaden();
#if PICO
  startGrund = resetGrundText(rp2040.getResetReason());
#else
  startGrund = resetGrundText(esp_reset_reason());
#endif
  startZaehler = prefs.getUInt("starts", 0) + 1;
  prefs.putUInt("starts", startZaehler);
  Serial.printf("Start %lu, Grund: %s\n", (unsigned long)startZaehler, startGrund);

  wifiVerbinden();
  httpStarten();
#if !PICO
  xTaskCreate(anmeldeAufgabe, "anmelden", 8192, nullptr, 1, nullptr);
#endif
}

void loop() {
  eingaengeLesen();
  leuchtenStellen();
  wifiPflegen();
  server.handleClient();
  if (WiFi.status() == WL_CONNECTED) ssePflegen();
  rgbPflegen();
  seriellPflegen();
#if PICO
  anmeldungPflegen();
  if (neustartWunsch) { delay(300); rp2040.reboot(); }
#else
  if (neustartWunsch) { delay(300); ESP.restart(); }
#endif
  delay(2);
}
