/*
  Ausgaenge der Signalsaeule mit 5 V - Arduino Mega 2560 hinter dem Pico W
  ---------------------------------------------------------------------------
  Der Pico W steuert die Saeule, schaltet aber nur mit 3,3 V, und damit ziehen
  die MOSFET-Module und das Ton-Relais nicht durch (Max, 6.12.2026). Dieser
  Sketch macht aus dem Mega fuenf 5-V-Ausgaenge, die der Pico ueber zwei
  Draehte stellt. Der Mega entscheidet nichts.

  Verdrahtung

    Pico Stift 6 (GP4, TX)  ->  Mega RX1 (Pin 19)
    Pico Stift 3 (GND)      ->  Mega GND
    (dritter Draht nur, wenn der Mega den Pico versorgt: Mega 5V -> Pico
     Stift 39, VSYS)

    Mega D3  gruen      D4  orange     D5  rot     D6  Hinweis     D7  Ton
    - dieselben Pins wie frueher am UNO R4, die Module bleiben, wie sie sind.

  Leitung: 115200 Baud, hundert Bytes je Sekunde, jedes 101x xxxx - oben die
  Kennung, unten Bit 0 gruen, 1 orange, 2 rot, 3 Hinweis, 4 Ton. Bleibt die
  Leitung eine halbe Sekunde still, geht alles aus: fehlt die Steuerung, ist
  die Saeule dunkel.

  Die LED auf dem Mega (D13) leuchtet, solange gueltige Bytes kommen.
  Am USB (115200) schreibt er bei jeder Aenderung das Bild mit.
*/

static const uint8_t PINS[5] = {3, 4, 5, 6, 7};
static const unsigned long STILLE_MS = 500;

static uint8_t bild = 0;
static unsigned long zuletzt = 0;
static bool leitungDa = false;

static void stellen(uint8_t neu) {
  if (neu == bild) return;
  bild = neu;
  for (uint8_t i = 0; i < 5; i++) digitalWrite(PINS[i], (bild >> i) & 1 ? HIGH : LOW);
  Serial.print("Bild ");
  for (int8_t i = 4; i >= 0; i--) Serial.print((bild >> i) & 1);
  Serial.println();
}

void setup() {
  for (uint8_t i = 0; i < 5; i++) {
    digitalWrite(PINS[i], LOW);
    pinMode(PINS[i], OUTPUT);
  }
  pinMode(LED_BUILTIN, OUTPUT);
  Serial.begin(115200);
  Serial1.begin(115200);
  Serial.println("Ausgaenge der Signalsaeule 1.0 - warte auf den Pico (RX1, Pin 19)");
}

void loop() {
  while (Serial1.available()) {
    const uint8_t b = (uint8_t)Serial1.read();
    if ((b & 0xE0) != 0xA0) continue;        // gestoert oder nicht fuer uns
    zuletzt = millis();
    if (!leitungDa) { leitungDa = true; digitalWrite(LED_BUILTIN, HIGH); Serial.println("Pico ist da"); }
    stellen(b & 0x1F);
  }
  if (leitungDa && millis() - zuletzt > STILLE_MS) {
    leitungDa = false;
    digitalWrite(LED_BUILTIN, LOW);
    stellen(0);
    Serial.println("Leitung still - alles aus");
  }
}
