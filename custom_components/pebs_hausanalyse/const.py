"""Konstanten und Einstellungsfelder von peBs Hausanalyse Live."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DOMAIN = "pebs_hausanalyse"
NAME = "peBs Hausanalyse Live"
GERAET = "Hausanalyse Live"
VERSION = "1.16.0"
REPO = "https://github.com/bryce2071/peBs-hausanalyse-live-ha"

# Karte (wird von der Integration ausgeliefert und auf allen Dashboards geladen)
STATIC_URL = "/pebs_hausanalyse_dateien"
KARTE_DATEI = "hausanalyse-karte.js"
KARTE_URL = f"{STATIC_URL}/{KARTE_DATEI}"

SIGNAL_NEU = f"{DOMAIN}_neu"
SPEICHER_VERSION = 1
LIVE_MINUTEN = 5  # Live-Lauf (aktuelle Zustände, Messung durchsetzen)
ANALYSE_MINUTE = 4  # stündlicher Lauf mit frischen Statistiken um hh:04
START_VERZOEGERUNG_S = 120
HISTORIE_TAGE = 36  # Stundenstatistik
TAGE_JAHR = 400  # Tagesstatistik
FUENF_TAGE = 8  # 5-Minuten-Statistik (Home Assistant hält sie standardmäßig 10 Tage)

# Grenzen für unplausible Zählersprünge (kWh je Zeitraum)
SPRUNG_GRENZE = {"5minute": 4.0, "hour": 40.0, "day": 600.0}

DIENST_ANALYSIEREN = "analysieren"
DIENST_MESSUNG = "messung"
DIENST_AUSBLENDEN = "befund_ausblenden"
DIENST_ERGEBNIS = "ergebnis"
DIENST_VERLAUF = "verlauf"
DIENST_ANTWORT = "befund_beantworten"
ANTWORTEN = ("gewollt", "geaendert", "notiz", "zuruecksetzen")
DIENST_GERAET = "geraet_angaben"
DIENST_GERAET_AUSBLENDEN = "geraet_ausblenden"
# Gerätedaten (Typenschild/Energielabel) je Gerät; Fotos liegen in config/pebs_hausanalyse/
GERAETE_DATEN_FELDER = ("hersteller_modell", "art", "baujahr", "klasse", "etikett_kwh", "notiz")
SIGNAL_TYPENSCHILD = f"{DOMAIN}_typenschild"
SIGNAL_GERAETE = f"{DOMAIN}_geraete"  # Geräteliste geändert (aus- oder eingeblendet) – Bilder anpassen
TYPENSCHILD_URL = "/api/pebs_hausanalyse/typenschild/{geraet}"
DATEI_ORDNER = "pebs_hausanalyse"
TYPENSCHILD_MAX_BYTES = 15 * 1024 * 1024
MESSUNG_AKTIONEN = ("starten", "weiter", "neu_zuordnen", "rundgang", "beenden", "abbrechen")

# Rückfragen an Claude – beantwortet von der geplanten Claude-Aufgabe des peBs Assistenten (dieselbe, die dort die
# Dokumente auswertet). Sofort-Start über dessen Dienst claude_starten (der API-Token liegt nur dort).
DIENST_AUFTRAG = "auftrag"  # Karte: Rückfrage stellen, abbrechen, entfernen, gelesen, Vorschlag übernehmen, Aufgabe merken
DIENST_RUECKFRAGEN = "rueckfragen"  # Karte: alle Rückfragen mit Stand des Assistenten
DIENST_OFFENE_AUFTRAEGE = "offene_auftraege"  # Claude-Aufgabe: fällige Rückfragen mit allem Zusammenhang
DIENST_AUFTRAG_SPEICHERN = "auftrag_speichern"  # Claude-Aufgabe: Antwort mit Vorschlägen und Quellen speichern
DIENST_DATEN_LESEN = "daten_lesen"  # Claude-Aufgabe: Messwerte und Zählerstände der Hausanalyse lesen (nur lesen)
AUFTRAG_AKTIONEN = ("neu", "abbrechen", "entfernen", "gelesen", "uebernehmen", "aufgabe")
SIGNAL_RUECKFRAGEN = f"{DOMAIN}_rueckfragen"  # Rückfragen geändert – nur der Status-Sensor schreibt neu
ASSISTENT_DOMAIN = "pebs_assistent"
ASSISTENT_STARTEN = "claude_starten"  # ab peBs Assistent 1.4.0: Start mit Sammelpause, nach laufendem Lauf, Grenze
ASSISTENT_STATUS = "claude_status"  # Sofort-Start möglich, Lauf unterwegs, wartende Start-Bitten
ASSISTENT_SENSOR = "sensor.pebs_assistent_in_arbeit"  # sofort_start, letzte_auswertung, naechster_lauf, wartet_…
AUFTRAG_UHRZEITEN = {"mittag": "12:00", "abend": "18:00", "morgen": "07:00"}  # heute Mittag, heute Abend, morgen früh
AUFTRAG_STUNDEN = (1, 2, 3, 6, 12)  # Auswahl „in … Stunden“ in der Karte (der Dienst nimmt 1–48)
AUFTRAG_LAEUFT_S = 60 * 60  # so lange gilt eine abgeholte Rückfrage als in Arbeit; danach ist sie wieder fällig
MAX_AUFTRAG_VERSUCHE = 3  # so oft wird eine Rückfrage abgeholt, danach gilt sie als gescheitert
MAX_SOFORT_JE_AUFTRAG = 2  # Sofort-Starts je Rückfrage, danach wartet sie auf den nächsten geplanten Lauf
MAX_AUFTRAEGE_JE_BEZUG = 20  # erledigte Rückfragen je Befund bzw. Bereich
MAX_AUFTRAEGE = 300
AUFTRAEGE_AUFHEBEN_TAGE = 400
MAX_AUFTRAEGE_JE_ABRUF = 3
SOFORT_PAUSE_S = 30  # sammeln, damit mehrere Rückfragen kurz hintereinander nur einen Lauf starten
SOFORT_NACH_LAUF_S = 20  # nach der Meldung eines Laufs: noch offene Rückfragen erneut starten
SOFORT_LAEUFT_S = 20 * 60  # so lange gilt ein von hier gestarteter Lauf als unterwegs, wenn er sich nicht meldet
SOFORT_VORRANG_S = 20 * 60  # warten Dokumente im Assistenten, startet er selbst – so lange nicht zusätzlich starten
SOFORT_FEHLER_PAUSE_S = 30 * 60
SOFORT_MAX_STUNDE = 4  # eigene Bremse
RUECKFRAGEN_TAKT_S = 300
DATEN_MAX_ZEILEN = 1000  # höchstens so viele Zeilen gibt daten_lesen auf einmal zurück


@dataclass(frozen=True)
class Feld:
    key: str
    art: str  # zahl | text | bool | entitaet | entitaeten | auswahl
    domain: tuple[str, ...] = ()
    device_class: tuple[str, ...] = ()
    standard: Any = None
    min: float | None = None
    max: float | None = None
    schritt: float | None = None
    einheit: str | None = None
    optionen: tuple[str, ...] = field(default_factory=tuple)


ENERGIE = ("energy",)
TEMP = ("temperature",)

ABSCHNITTE: dict[str, tuple[Feld, ...]] = {
    "haus": (
        Feld("wohnflaeche", "zahl", standard=150, min=20, max=2000, schritt=1, einheit="m²"),
        Feld("personen", "zahl", standard=4, min=1, max=12, schritt=1),
        Feld("baujahr", "zahl", standard=1995, min=1800, max=2100, schritt=1),
        Feld("gradtage", "zahl", standard=0, min=0, max=6000, schritt=10, einheit="Kd"),
        Feld("strompreis_entitaet", "entitaet", ("input_number", "sensor", "number")),
        Feld("strompreis", "zahl", standard=0.35, min=0, max=2, schritt=0.001, einheit="€/kWh"),
        Feld("einspeiseverguetung_entitaet", "entitaet", ("input_number", "sensor", "number")),
        Feld("einspeiseverguetung", "zahl", standard=0.08, min=0, max=1, schritt=0.001, einheit="€/kWh"),
        Feld("personen_entitaeten", "entitaeten", ("person",)),
        Feld("wetter", "entitaet", ("weather",)),
    ),
    "waermepumpe": (
        Feld("wp_luft", "bool", standard=True),
        Feld("wp_waerme_heizen", "entitaet", ("sensor",), ENERGIE),
        Feld("wp_waerme_ww", "entitaet", ("sensor",), ENERGIE),
        Feld("wp_strom_heizen", "entitaet", ("sensor",), ENERGIE),
        Feld("wp_strom_ww", "entitaet", ("sensor",), ENERGIE),
        Feld("wp_strom_messung", "entitaet", ("sensor",), ENERGIE),
        Feld("wp_leistung", "entitaet", ("sensor",), ("power",)),
        Feld("aussentemp", "entitaet", ("sensor",), TEMP),
        Feld("hk_vorlauf_ist", "entitaet", ("sensor",), TEMP),
        Feld("hk_vorlauf_soll", "entitaet", ("sensor",), TEMP),
        Feld("wp_vorlauf", "entitaet", ("sensor",), TEMP),
        Feld("wp_ruecklauf", "entitaet", ("sensor",), TEMP),
        Feld("wp_volumenstrom", "entitaet", ("sensor",), ("volume_flow_rate",)),
        Feld("wp_inverter", "entitaet", ("sensor",), ("power",)),
        Feld("waermetraeger", "auswahl", standard="wasser", optionen=("wasser", "propylenglykol", "ethylenglykol")),
        Feld("glykol_anteil", "zahl", standard=30, min=0, max=60, schritt=1, einheit="%"),
        Feld("ww_temp", "entitaet", ("sensor",), TEMP),
        Feld("ww_soll", "entitaet", ("sensor", "number")),
        Feld("verdichter", "entitaet", ("binary_sensor",)),
        Feld("abtauen", "entitaet", ("binary_sensor",)),
        Feld("wp_ww_betrieb", "entitaet", ("binary_sensor",)),
        Feld("wp_sperre", "entitaet", ("binary_sensor",)),
        Feld("wp_fehler", "entitaet", ("binary_sensor",)),
        Feld("wp_fehlertext", "entitaet", ("sensor",)),
        Feld("heizkurve", "entitaet", ("number", "input_number")),
    ),
    "heizung": (
        Feld("thermostate", "entitaeten", ("climate",)),
        Feld("raumfuehler", "entitaeten", ("sensor",), TEMP),
        Feld("raumregler", "entitaeten", ("climate",)),
        Feld("regler_schalter", "entitaeten", ("switch", "input_boolean")),
        Feld("fenster", "entitaeten", ("binary_sensor",)),
        Feld("heizkoerper_ohne", "text"),
    ),
    "strom": (
        Feld("netz_bezug", "entitaet", ("sensor",), ENERGIE),
        Feld("netz_einspeisung", "entitaet", ("sensor",), ENERGIE),
        Feld("netz_leistung", "entitaet", ("sensor",), ("power",)),
        Feld("grundlast_quelle", "entitaet", ("sensor",), ("power",)),
        Feld("pv_energie", "entitaeten", ("sensor",), ENERGIE),
        Feld("pv_leistung", "entitaeten", ("sensor",), ("power",)),
        Feld("pv_prognose_heute", "entitaet", ("sensor",)),
        Feld("pv_prognose_morgen", "entitaet", ("sensor",)),
        Feld("wechselrichter_fehler", "entitaeten", ("sensor", "binary_sensor")),
        Feld("akku_laden", "entitaet", ("sensor",), ENERGIE),
        Feld("akku_entladen", "entitaet", ("sensor",), ENERGIE),
        Feld("akku_soc", "entitaet", ("sensor",), ("battery",)),
        Feld("akku_kapazitaet", "zahl", standard=0, min=0, max=200, schritt=0.1, einheit="kWh"),
    ),
    "mobilitaet": (
        Feld("wallbox_energie", "entitaet", ("sensor",), ENERGIE),
        Feld("wallbox_leistung", "entitaet", ("sensor",), ("power",)),
        Feld("auto_name", "text", standard="E-Auto"),
        Feld("auto_soc", "entitaet", ("sensor",)),
        Feld("auto_km", "entitaet", ("sensor",)),
        Feld("auto_ladegrenze", "entitaet", ("sensor", "number")),
        Feld("auto_gesundheit", "entitaet", ("sensor",)),
        Feld("solaranteil", "entitaet", ("sensor",)),
        Feld("auto_referenz", "zahl", standard=17.7, min=8, max=40, schritt=0.1, einheit="kWh/100 km"),
    ),
    "geraete": (
        Feld("kuehlschrank", "entitaet", ("sensor",), ENERGIE),
        Feld("waschmaschine", "entitaet", ("sensor",), ENERGIE),
        Feld("trockner", "entitaet", ("sensor",), ENERGIE),
        Feld("geschirrspueler", "entitaet", ("sensor",), ENERGIE),
        Feld("weitere_geraete", "entitaeten", ("sensor",), ENERGIE),
        Feld("lichter", "entitaeten", ("light", "switch")),
        Feld("lampe_watt", "zahl", standard=8, min=0.5, max=500, schritt=0.5, einheit="W"),
        Feld("lampen_watt", "text"),
    ),
    "messung": (
        Feld("messfuehler", "entitaeten", ("sensor",), TEMP),
        Feld("test_raum", "text", standard="Wohnzimmer"),
        Feld("test_heizkoerper", "text", standard=""),
        Feld("test_temperatur", "zahl", standard=24.0, min=20, max=28, schritt=0.5, einheit="°C"),
    ),
}

FELDER: dict[str, Feld] = {f.key: f for felder in ABSCHNITTE.values() for f in felder}
STANDARD: dict[str, Any] = {f.key: f.standard for f in FELDER.values() if f.standard is not None}

# Kennzahl-Sensoren: Schlüssel im Ergebnis → (Name, Einheit, Symbol, Nachkommastellen)
KENNZAHLEN: dict[str, tuple[str, str | None, str, int]] = {
    "cop_7_tage": ("Arbeitszahl 7 Tage", None, "mdi:gauge", 2),
    "cop_gestern": ("Arbeitszahl gestern", None, "mdi:gauge", 2),
    "cop_saison": ("Arbeitszahl seit 1. September", None, "mdi:calendar-range", 2),
    "cop_jetzt": ("COP jetzt (geschätzt)", None, "mdi:gauge", 1),
    "waerme_jetzt": ("Wärmeleistung jetzt", "kW", "mdi:fire", 1),
    "effizienz_je_kelvin": ("Effizienz je Kelvin weniger Vorlauf", "%", "mdi:thermometer-minus", 1),
    "waerme_je_gradtag": ("Heizwärme je Gradtag", "kWh/Kd", "mdi:thermometer-lines", 2),
    "heizwaerme_m2": ("Heizwärme je m² und Jahr", "kWh/m²", "mdi:home-thermometer", 0),
    "wp_strom_m2": ("WP-Strom je m² und Jahr", "kWh/m²", "mdi:home-lightning-bolt-outline", 0),
    "starts_gestern": ("Verdichter-Starts gestern", None, "mdi:restart", 0),
    "laufzeit_min": ("Verdichter-Laufzeit im Mittel", "min", "mdi:timer-outline", 0),
    "warmwasser_tag": ("Warmwasser-Wärme je Tag", "kWh", "mdi:water-boiler", 1),
    "raumkomfort": ("Räume im Wohlfühlbereich", "%", "mdi:sofa-outline", 0),
    "raeume_zu_kalt": ("Räume zu kalt", None, "mdi:snowflake-thermometer", 0),
    "verbrauch_heute": ("Stromverbrauch heute", "kWh", "mdi:lightning-bolt", 1),
    "haushaltsstrom_jahr": ("Haushaltsstrom hochgerechnet", "kWh", "mdi:home-outline", 0),
    "grundlast": ("Grundlast nachts", "W", "mdi:power-plug-outline", 0),
    "prognose_treffer": ("PV-Prognose trifft", "%", "mdi:bullseye-arrow", 0),
    "eigenverbrauch_7_tage": ("Eigenverbrauch 7 Tage", "%", "mdi:home-import-outline", 0),
    "autarkie_7_tage": ("Autarkie 7 Tage", "%", "mdi:shield-home-outline", 0),
    "akku_wirkungsgrad": ("Akku-Wirkungsgrad 30 Tage", "%", "mdi:battery-heart-variant", 0),
    "kuehlschrank_tag": ("Kühlschrank je Tag", "kWh", "mdi:fridge-outline", 2),
    "waschmaschine_woche": ("Waschgänge 7 Tage", None, "mdi:washing-machine", 0),
    "trockner_woche": ("Trocknungen 7 Tage", None, "mdi:tumble-dryer", 0),
    "geschirrspueler_woche": ("Spülgänge 7 Tage", None, "mdi:dishwasher", 0),
    "lichtstunden_gestern": ("Lampenstunden gestern", "h", "mdi:lightbulb-on-outline", 1),
    "fenster_offen_gestern_h": ("Fenster offen gestern", "h", "mdi:window-open", 1),
    "auto_verbrauch": ("E-Auto Verbrauch 30 Tage", "kWh/100 km", "mdi:car-electric", 1),
}
