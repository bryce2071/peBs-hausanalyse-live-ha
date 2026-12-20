"""peBs-Verbund (ab 1.19.0) – ohne Home Assistant.

Zentrale im peBs Assistenten (ab 1.69.0, Beschreibung dort in ``docs/verbund.md``). Aus einem Befund entstehen über
„Weitergeben“ (Als Aufgabe, Claude fragen) Aufgaben und Fragen. Beantwortest du den Befund („So gewollt“, „Geändert“),
meldet die Integration das der Zentrale mit dem Schlüssel des Befunds – sie hakt die Aufgabe in peBs Familienaufgaben
ab und legt Claude-Fragen ab; „Zurücksetzen“ öffnet sie wieder.
"""

from __future__ import annotations

from typing import Any

QUELLE = "peBs Hausanalyse Live"  # = HERKUNFT in der Karte (Quelle in „Weitergeben“)
STATUS = {"gewollt": "erledigt", "geaendert": "erledigt"}


def wg_schluessel(quelle: str, eintrag_id: str) -> str:
    """Schlüssel eines Eintrags wie PebsWeitergeben.schluessel in der Karte (FNV-1a über UTF-16, Basis 36)."""
    h = 0x811C9DC5
    roh = f"{quelle}|{eintrag_id}".encode("utf-16-le")
    for i in range(0, len(roh), 2):
        h ^= roh[i] | (roh[i + 1] << 8)
        h = (h * 0x01000193) & 0xFFFFFFFF
    ziffern = "0123456789abcdefghijklmnopqrstuvwxyz"
    aus = ""
    while True:
        h, r = divmod(h, 36)
        aus = ziffern[r] + aus
        if not h:
            return f"w{aus}"


def befund_schluessel(befund_id: str) -> str:
    """Schlüssel aus „Weitergeben“ eines Befunds (id „befund:<Kennung>“ in der Karte)."""
    return wg_schluessel(QUELLE, f"befund:{befund_id}")


def meldung(befund_id: str, antwort: str, alt: dict[str, Any] | None, titel: str) -> dict[str, Any] | None:
    """Was der Zentrale zu melden ist (ohne herkunft) – oder None: „So gewollt“/„Geändert“ → erledigt, „Zurücksetzen“
    nach einer solchen Antwort → offen; eine Notiz allein ändert nichts."""
    if antwort in STATUS:
        stand = STATUS[antwort]
    elif antwort == "zuruecksetzen" and (alt or {}).get("art") in STATUS:
        stand = "offen"
    else:
        return None
    return {"id": f"befund:{befund_id}", "status": stand, "titel": str(titel or "")[:200],
            "schluessel": befund_schluessel(befund_id)}
