"""Die LED-Matrix der Schaltbox (UNO R4 WiFi, zwoelf mal acht Punkte).

Seit Firmware 1.7.0 ist die Matrix von selbst dunkel; Home Assistant bestellt,
was sie zeigt (`POST /api/matrix`): nichts, die drei Eingaenge als Balken,
einen Text oder ein freies Bild. Die Bilder liegen hier und gehen als Punkte
an die Box - ein neues Bild braucht also keine neue Firmware.
"""
from __future__ import annotations

from typing import Any

MODUS_AUS = "aus"
MODUS_EINGAENGE = "eingaenge"
MODUS_TEXT = "text"
MODUS_PUNKTE = "punkte"

BREITE = 12
HOEHE = 8
TEXT_MAX = 60
TEMPO_MIN_MS = 30
TEMPO_MAX_MS = 1000

# Jedes Bild: acht Zeilen zu zwoelf Zeichen, "#" leuchtet.
BILDER: dict[str, tuple[str, ...]] = {
    "haken": (
        "............",
        "..........#.",
        ".........#..",
        "........#...",
        ".#.....#....",
        "..#...#.....",
        "...#.#......",
        "....#.......",
    ),
    "kreuz": (
        "..#......#..",
        "...#....#...",
        "....#..#....",
        ".....##.....",
        ".....##.....",
        "....#..#....",
        "...#....#...",
        "..#......#..",
    ),
    "achtung": (
        ".....##.....",
        ".....##.....",
        ".....##.....",
        ".....##.....",
        ".....##.....",
        "............",
        ".....##.....",
        ".....##.....",
    ),
    "pfeil_hoch": (
        ".....##.....",
        "....####....",
        "...######...",
        "..########..",
        ".....##.....",
        ".....##.....",
        ".....##.....",
        ".....##.....",
    ),
    "pfeil_runter": (
        ".....##.....",
        ".....##.....",
        ".....##.....",
        ".....##.....",
        "..########..",
        "...######...",
        "....####....",
        ".....##.....",
    ),
    "herz": (
        "..##....##..",
        ".####..####.",
        ".##########.",
        ".##########.",
        "..########..",
        "...######...",
        "....####....",
        ".....##.....",
    ),
    "smiley": (
        "...######...",
        "..#......#..",
        ".#..#..#..#.",
        ".#........#.",
        ".#.#....#.#.",
        ".#..####..#.",
        "..#......#..",
        "...######...",
    ),
    "voll": ("############",) * 8,
}

# Was die Auswahl in Home Assistant anbietet (Schluessel, in dieser Reihenfolge)
OPTIONEN: list[str] = [MODUS_AUS, MODUS_EINGAENGE, MODUS_TEXT, *BILDER]

_UMLAUTE = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss", "€": "EUR"})


def umschreiben(text: str) -> str:
    """Die Schrift der Matrix kennt nur ASCII: Umlaute umschreiben, den Rest weglassen."""
    sauber = str(text).translate(_UMLAUTE).encode("ascii", "ignore").decode()
    return "".join(z for z in sauber if " " <= z < "\x7f")[:TEXT_MAX]


def hex_aus_zeilen(zeilen: Any) -> str:
    """Acht Zeilen zu zwoelf Zeichen -> 24 Hex-Zeichen. Alles ausser ".", " ", "0", "_" und "-" leuchtet.

    Nimmt eine Liste oder einen Text mit Zeilenumbruechen bzw. "/" dazwischen.
    """
    if isinstance(zeilen, str):
        zeilen = [z for z in zeilen.replace("/", "\n").splitlines() if z.strip() != ""] or [""]
    zeilen = [str(z) for z in zeilen]
    if len(zeilen) != HOEHE or any(len(z) != BREITE for z in zeilen):
        raise ValueError(f"Ein Bild hat {HOEHE} Zeilen zu {BREITE} Zeichen")
    teile = []
    for z in zeilen:
        wert = 0
        for zeichen in z:
            wert = (wert << 1) | (0 if zeichen in ". 0_-" else 1)
        teile.append(f"{wert:03X}")
    return "".join(teile)


BILD_HEX: dict[str, str] = {name: hex_aus_zeilen(zeilen) for name, zeilen in BILDER.items()}


def auswahl(matrix: dict[str, Any] | None) -> str | None:
    """Welche Option der Auswahl zeigt die Box gerade? None = ein eigenes Bild."""
    if not isinstance(matrix, dict):
        return None
    modus = matrix.get("modus")
    if modus in (MODUS_AUS, MODUS_EINGAENGE, MODUS_TEXT):
        return modus
    punkte = str(matrix.get("punkte") or "").upper()
    for name, wert in BILD_HEX.items():
        if wert == punkte:
            return name
    return None
