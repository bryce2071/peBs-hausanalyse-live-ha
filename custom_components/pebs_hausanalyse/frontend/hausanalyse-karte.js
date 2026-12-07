/*
 * peBs Hausanalyse Live – Karte „hausanalyse-karte“
 *
 * Zeigt den Gesamtstatus, je Bereich (Wärmepumpe, Räume, Strom, PV, Wallbox, Geräte, Licht, Fenster, Messwerte) eine
 * aufklappbare Zeile mit Kennzahlen und Befunden (Was ist los – was kostet es – warum – was tun), den Verlauf aller
 * Befunde der letzten Tage und die geführte Heizkörper-Messung mit Anleitung, Fortschritt, Knöpfen und Ergebnissen.
 *
 *   type: custom:hausanalyse-karte
 *   titel: Hausanalyse             # optional
 *   bereiche: [waermepumpe, heizung]   # optional, sonst alle
 *   nur_auffaellig: false          # nur Bereiche mit Hinweis/Warnung/Störung zeigen
 *   verlauf: true                  # Verlauf der Befunde anzeigen (Standard: ja)
 *   messung: true                  # Heizkörper-Messung anzeigen (Standard: ja)
 *   nur_messung: false             # nur die Heizkörper-Messung zeigen
 *   nur_messtemperatur: false      # nur die Mess-Solltemperatur als Kachel: Wert, „?“ daneben klappt die Erklärung
 *                                  # auf und zu, darunter − / + (der Titel ist dann der Name der Kachel)
 *
 * Wird von der Integration automatisch geladen – eine Ressource ist nicht nötig.
 */

(() => {
  const VERSION = "1.9.0";
  const TYP = "hausanalyse-karte";
  const DOMAIN = "pebs_hausanalyse";
  const STATUS = "sensor.hausanalyse_status";
  const MESSUNG = "sensor.hausanalyse_heizkoerper_messung";
  const MESSTEMP = "number.hausanalyse_messtemperatur";
  const RANG = { ok: 0, info: 1, hinweis: 2, warnung: 3, alarm: 4, inaktiv: -1 };
  const FARBE = {
    ok: "var(--success-color, #43a047)",
    info: "var(--info-color, #039be5)",
    hinweis: "#f9a825",
    warnung: "var(--warning-color, #ef6c00)",
    alarm: "var(--error-color, #db4437)",
    inaktiv: "var(--disabled-text-color, #9e9e9e)",
  };
  const STUFE_TEXT = {
    ok: "In Ordnung", info: "Info", hinweis: "Verbesserung", warnung: "Prüfen", alarm: "Störung", inaktiv: "nicht eingerichtet",
  };
  const KNOPF = {
    starten: ["Messung starten", "mdi:play"],
    weiter: ["Weiter", "mdi:skip-next"],
    neu_zuordnen: ["Zuordnung neu", "mdi:restore"],
    rundgang: ["Rundgang starten", "mdi:skip-next"],
    beenden: ["Messung beenden", "mdi:flag-checkered"],
    abbrechen: ["Abbrechen", "mdi:stop"],
  };
  const RUECKFRAGE = {
    abbrechen: "Messung wirklich abbrechen? Thermostate und Regler werden zurückgestellt.",
    beenden: "Messung hier beenden? Das Ergebnis der bisherigen Runden bleibt.",
  };

  // Knopf aus der Ansicht: neues Format {aktion, text, icon, art} oder alter Text-Schlüssel
  const knopfDaten = (k) => {
    if (k && typeof k === "object") {
      return { aktion: k.aktion, text: k.text || (KNOPF[k.aktion] || [k.aktion])[0], icon: k.icon || (KNOPF[k.aktion] || [0, "mdi:circle"])[1], art: k.art || "" };
    }
    const [text, icon] = KNOPF[k] || [k, "mdi:circle"];
    return { aktion: k, text, icon, art: k === "weiter" || k === "starten" ? "haupt" : k === "abbrechen" ? "gefahr" : "" };
  };
  const URTEIL_FARBE = { ok: FARBE.ok, hinweis: FARBE.hinweis, warnung: FARBE.warnung, info: FARBE.info };

  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  const zeit = (iso) => {
    const d = new Date(iso || "");
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  };

  const datum = (iso) => {
    const d = new Date(iso || "");
    return Number.isNaN(d.getTime()) ? null : d;
  };
  const tagSchluessel = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const tagKurz = (d) => d.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
  const uhr = (d) => d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const VERLAUF_TAGE = [14, 30, 90, 400];
  /** Rückfrage vor dem Ausblenden eines Geräts. */
  const ausblendenFrage = (name) => `„${name}“ für immer ausblenden?\n\nEs wird dann nicht mehr ausgewertet und nirgends mehr `
    + "angezeigt – auch nicht, wenn die Erkennung es wieder vorschlägt. Wieder einblenden geht unter Haushaltsgeräte → "
    + "Gerätedaten und Typenschilder → Ausgeblendete Geräte.";
  const zahlText = (x) => Number(x).toLocaleString("de-DE", { maximumFractionDigits: 2 });
  /** Zahl auf Deutsch mit min bis max Nachkommastellen: zahlDe(23, 1, 1) = „23,0“, zahlDe(23.5) = „23,5“. */
  const zahlDe = (x, min = 0, max = 1) => Number(x).toLocaleString("de-DE", { minimumFractionDigits: min, maximumFractionDigits: max });

  /** Nächster Wert nach − (richtung −1) oder + (richtung 1): auf das Raster der Entität (step) und in ihre Grenzen. */
  const stufe = (wert, richtung, attr = {}) => {
    const schritt = Number(attr.step) > 0 ? Number(attr.step) : 0.5;
    const min = attr.min !== undefined && Number.isFinite(Number(attr.min)) ? Number(attr.min) : -Infinity;
    const max = attr.max !== undefined && Number.isFinite(Number(attr.max)) ? Number(attr.max) : Infinity;
    const roh = Math.round((Number(wert) + richtung * schritt) / schritt) * schritt;
    return Math.min(max, Math.max(min, Math.round(roh * 1000) / 1000));
  };

  /** Erklärung hinter dem „?“ der Mess-Solltemperatur (Bereich aus der Entität). */
  const messtempHilfe = (attr = {}) => {
    const einheit = attr.unit_of_measurement || "°C";
    const grenzen = Number.isFinite(Number(attr.min)) && Number.isFinite(Number(attr.max)) && attr.min !== undefined && attr.max !== undefined
      ? `Einstellbar von ${zahlDe(attr.min)} bis ${zahlDe(attr.max)} ${einheit}, Standard 24 ${einheit}.`
      : `Standard 24 ${einheit}.`;
    return "<p>Auf diesen Wert stellt die Hausanalyse während einer Messrunde die Funk-Thermostate der gemessenen Heizkörper. "
      + "Er soll über der Raumtemperatur liegen, damit die Ventile offen bleiben. Dann zeigt die Messung, wie viel warmes "
      + "Wasser wirklich am Heizkörper ankommt, und nicht, wie stark das Thermostat gerade drosselt.</p><ul>"
      + "<li>Wirkt erst, wenn eine Messrunde läuft. Änderungen während der Messung gelten sofort.</li>"
      + "<li>Betroffen sind nur die Thermostate der Heizkörper in der laufenden Runde. Der Raum-Regler dieser Räume "
      + "(z. B. Thermosmart) macht so lange Pause. Alle 5 Minuten wird nachgestellt, falls jemand am Thermostat dreht.</li>"
      + "<li>Nach jeder Runde und beim Abbrechen kommen die alten Sollwerte zurück. Heizkörper ohne Funk-Thermostat "
      + "betrifft das nicht.</li>"
      + "<li>Faustregel: 2–3 °C über dem, was die Thermostate sonst anzeigen. Sie messen direkt am Heizkörper, dort ist es "
      + "oft wärmer als im Raum. Wird der Raum fast so warm wie dieser Wert, drosseln die Thermostate – das Ergebnis "
      + "weist dann darauf hin.</li>"
      + `<li>${esc(grenzen)}</li></ul>`;
  };

  /** Foto fürs Hochladen verkleinern (längste Seite 2400 px, JPEG) – die Schrift auf dem Typenschild bleibt lesbar. */
  const verkleinern = async (datei, max = 2400) => {
    try {
      let bild;
      try {
        bild = await createImageBitmap(datei, { imageOrientation: "from-image" });
      } catch (err) {
        bild = await createImageBitmap(datei);
      }
      const f = Math.min(1, max / Math.max(bild.width, bild.height));
      const leinwand = document.createElement("canvas");
      leinwand.width = Math.round(bild.width * f);
      leinwand.height = Math.round(bild.height * f);
      leinwand.getContext("2d").drawImage(bild, 0, 0, leinwand.width, leinwand.height);
      return await new Promise((fertig) => leinwand.toBlob((b) => fertig(b || datei), "image/jpeg", 0.88));
    } catch (err) {
      return datei;
    }
  };

  /** Verlauf nach dem Tag des Beginns gruppieren, neueste zuerst: „Heute“, „Gestern“, „Mi., 02.12.“ … */
  const verlaufGruppen = (eintraege, jetzt = new Date(), nurBeendet = false) => {
    const heute = tagSchluessel(jetzt);
    const gestern = tagSchluessel(new Date(jetzt.getFullYear(), jetzt.getMonth(), jetzt.getDate() - 1));
    const gruppen = new Map();
    for (const e of eintraege || []) {
      if (nurBeendet && !e.bis) continue;
      const d = datum(e.seit);
      if (!d) continue;
      const k = tagSchluessel(d);
      if (!gruppen.has(k)) {
        const titel = k === heute ? "Heute" : k === gestern ? "Gestern"
          : d.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" });
        gruppen.set(k, { tag: k, titel, eintraege: [] });
      }
      gruppen.get(k).eintraege.push(e);
    }
    return [...gruppen.values()].sort((a, b) => (a.tag < b.tag ? 1 : a.tag > b.tag ? -1 : 0));
  };

  /** Die Antwort des Nutzers auf einen Befund als Absatz (leer ohne Antwort). */
  const antwortText = (a) => {
    if (!a || !a.art) return "";
    const wort = { gewollt: "So gewollt", geaendert: "Als geändert gemeldet", notiz: "Notiz" }[a.art] || a.art;
    const d = datum(a.zeit);
    return `<p><span class="lbl">Deine Antwort: </span>${esc(wort)}${a.notiz ? ` – „${esc(a.notiz)}“` : ""}`
      + `${d ? ` (${esc(tagKurz(d))} ${esc(uhr(d))})` : ""}${a.besteht ? " – <b>besteht aber weiterhin.</b>" : ""}</p>`;
  };

  /** Von wann bis wann ein Befund bestand: „04.12. 08:04 – 13:04 · danach nicht mehr festgestellt“. */
  const zeitraumText = (e) => {
    const s = datum(e.seit);
    const b = datum(e.bis);
    if (!s) return "";
    if (!b) return `seit ${tagKurz(s)} ${uhr(s)} · besteht noch`;
    const bis = tagSchluessel(s) === tagSchluessel(b) ? uhr(b) : `${tagKurz(b)} ${uhr(b)}`;
    return `${tagKurz(s)} ${uhr(s)} – ${bis} · ${e.ende === "neu" ? "danach neuer Stand" : "danach nicht mehr festgestellt"}`;
  };

  /** Bereiche in Anzeige-Reihenfolge: auffällige zuerst, innerhalb gleicher Stufe wie geliefert. */
  const ordnen = (bereiche, auswahl, nurAuffaellig) => {
    let liste = (bereiche || []).filter((b) => b.key !== "messung");
    if (Array.isArray(auswahl) && auswahl.length) liste = liste.filter((b) => auswahl.includes(b.key));
    if (nurAuffaellig) liste = liste.filter((b) => (RANG[b.status] ?? 0) >= RANG.hinweis);
    return liste
      .map((b, i) => ({ ...b, _i: i }))
      .sort((a, b) => (RANG[b.status] ?? 0) - (RANG[a.status] ?? 0) || a._i - b._i);
  };

  /** Sehr einfaches Markdown als Ersatz, falls ha-markdown (noch) fehlt: **fett**, Listen, Absätze. */
  const miniMarkdown = (text) => {
    const zeilen = String(text || "").split("\n");
    let html = "";
    let liste = null;
    const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    for (const z of zeilen) {
      const m = z.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/);
      if (m) {
        const art = /^\s*\d+\./.test(z) ? "ol" : "ul";
        if (liste !== art) {
          if (liste) html += `</${liste}>`;
          html += `<${art}>`;
          liste = art;
        }
        html += `<li>${inline(m[1])}</li>`;
      } else {
        if (liste) {
          html += `</${liste}>`;
          liste = null;
        }
        if (z.trim()) html += `<p>${inline(z)}</p>`;
      }
    }
    if (liste) html += `</${liste}>`;
    return html;
  };

  let markdownWarten = null;
  const markdownBereit = () => {
    if (customElements.get("ha-markdown")) return Promise.resolve(true);
    if (!markdownWarten) {
      markdownWarten = Promise.race([
        customElements.whenDefined("ha-markdown").then(() => true),
        new Promise((r) => setTimeout(() => r(false), 3000)),
      ]);
    }
    return markdownWarten;
  };

  const STIL = `
    :host { display: block; }
    ha-card { padding: 12px 14px 14px; }
    .kopf { display: flex; align-items: center; gap: 10px; }
    .kopf ha-icon.status { --mdc-icon-size: 34px; }
    .kopf .text { flex: 1; min-width: 0; }
    .kopf .titel { font-size: 1.15em; font-weight: 600; }
    .kopf .zus { color: var(--secondary-text-color); font-size: 0.92em; line-height: 1.35; }
    .kopf .stand { color: var(--secondary-text-color); font-size: 0.8em; margin-top: 2px; }
    button.icon { background: none; border: none; color: var(--secondary-text-color); cursor: pointer; padding: 6px; border-radius: 50%; }
    button.icon:hover { background: var(--secondary-background-color); }
    button.icon.dreht ha-icon { animation: drehen 1s linear infinite; }
    @keyframes drehen { to { transform: rotate(360deg); } }
    details { border-top: 1px solid var(--divider-color); }
    details.bereich > summary { display: flex; align-items: center; gap: 10px; padding: 10px 2px; cursor: pointer; list-style: none; }
    summary::-webkit-details-marker { display: none; }
    details.bereich > summary .name { font-weight: 500; }
    details.bereich > summary .unter { display: block; color: var(--secondary-text-color); font-size: 0.85em; font-weight: 400;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    details.bereich > summary .mitte { flex: 1; min-width: 0; }
    .chip { font-size: 0.75em; padding: 2px 8px; border-radius: 10px; color: #fff; white-space: nowrap; }
    .pfeil { transition: transform 0.2s; color: var(--secondary-text-color); }
    details[open] > summary .pfeil { transform: rotate(180deg); }
    .inhalt { padding: 0 2px 10px 34px; }
    .kennzahlen { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 6px; margin: 2px 0 8px; }
    .kz { background: var(--secondary-background-color); border-radius: 8px; padding: 6px 8px; }
    .kz .n { font-size: 0.75em; color: var(--secondary-text-color); }
    .kz .w { font-weight: 600; }
    .kz .v { font-size: 0.72em; color: var(--secondary-text-color); }
    .kz.mit-aus { position: relative; }
    .kz.mit-aus .n { padding-right: 20px; }
    button.kz-aus { position: absolute; top: 2px; right: 2px; display: flex; padding: 3px; border: none; border-radius: 50%;
      background: none; color: var(--secondary-text-color); opacity: 0.6; cursor: pointer; }
    button.kz-aus:hover { opacity: 1; background: var(--card-background-color, #fff); }
    button.kz-aus ha-icon { --mdc-icon-size: 16px; }
    .knoepfe button.leise { border-color: var(--divider-color); color: var(--secondary-text-color); }
    .aus-zeile { display: flex; align-items: center; gap: 8px; padding: 4px 0; }
    .aus-zeile .t { flex: 1; min-width: 0; overflow-wrap: anywhere; }
    .aus-zeile .wann { display: block; font-size: 0.78em; color: var(--secondary-text-color); }
    .aus-zeile .knoepfe { margin: 0; flex: none; }
    details.befund { border: none; margin: 4px 0; }
    details.befund > summary { display: flex; gap: 8px; align-items: flex-start; cursor: pointer; list-style: none; padding: 4px 0; }
    details.befund > summary ha-icon { --mdc-icon-size: 20px; flex: none; }
    details.befund > summary .t { flex: 1; }
    .befund .koerper { padding: 2px 0 6px 28px; font-size: 0.92em; line-height: 1.4; }
    .befund .koerper p { margin: 4px 0; }
    .befund .koerper .lbl { font-weight: 600; }
    details.befund > summary .euro { font-size: 0.8em; color: var(--secondary-text-color); white-space: nowrap; padding-top: 2px; }
    .befund .wann { display: block; font-size: 0.78em; color: var(--secondary-text-color); }
    .verlauf .tag { font-weight: 600; font-size: 0.85em; margin: 12px 0 2px; color: var(--secondary-text-color); }
    .verlauf .fuss { color: var(--secondary-text-color); font-size: 0.8em; }
    .filter { display: flex; flex-wrap: wrap; gap: 6px; margin: 2px 0 6px; }
    .filter button { display: flex; align-items: center; border: 1px solid var(--divider-color); border-radius: 14px; background: none;
      color: var(--primary-text-color); padding: 3px 10px; cursor: pointer; font: inherit; font-size: 0.85em; }
    .filter button.an { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
    .filter button ha-icon { --mdc-icon-size: 16px; }
    .marke { font-size: 0.75em; padding: 1px 7px; border-radius: 10px; color: #fff; background: var(--success-color, #43a047);
      white-space: nowrap; align-self: center; }
    .antwort { margin: 8px 0 4px; }
    .antwort textarea { width: 100%; box-sizing: border-box; font: inherit; font-size: 0.92em; padding: 6px 8px; border-radius: 8px;
      border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color);
      resize: vertical; }
    .knoepfe.klein { margin: 6px 0 4px; gap: 6px; }
    .knoepfe.klein button { padding: 3px 10px; font-size: 0.85em; }
    .knoepfe.klein button ha-icon { --mdc-icon-size: 16px; }
    .knoepfe label.knopf { display: flex; align-items: center; gap: 4px; border: 1px solid var(--primary-color); border-radius: 18px;
      padding: 3px 10px; color: var(--primary-color); cursor: pointer; font-size: 0.85em; }
    .knoepfe label.knopf ha-icon { --mdc-icon-size: 16px; }
    details.geraet { margin: 4px 0; border-top: 1px solid var(--divider-color); }
    details.geraet > summary { display: flex; gap: 8px; align-items: flex-start; cursor: pointer; list-style: none; padding: 6px 0; }
    details.geraet > summary .t { flex: 1; font-weight: 500; }
    details.geraet > summary .euro { font-size: 0.8em; color: var(--secondary-text-color); text-align: right; }
    .geraet .koerper { padding: 0 0 8px; font-size: 0.92em; }
    .feld { display: block; margin: 6px 0; }
    .feld span { display: block; font-size: 0.8em; color: var(--secondary-text-color); margin-bottom: 2px; }
    .feld input { width: 100%; box-sizing: border-box; font: inherit; padding: 6px 8px; border-radius: 8px;
      border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color); }
    img.typenschild { display: block; max-width: 100%; max-height: 280px; border-radius: 8px; margin: 4px 0 8px; }
    .befund .quelle { color: var(--secondary-text-color); font-size: 0.8em; }
    .befund .aus { color: var(--secondary-text-color); font-size: 0.8em; cursor: pointer; text-decoration: underline; }
    table { width: 100%; border-collapse: collapse; font-size: 0.88em; margin: 4px 0 8px; }
    th, td { text-align: left; padding: 3px 4px; border-bottom: 1px solid var(--divider-color); vertical-align: top; }
    th { color: var(--secondary-text-color); font-weight: 500; }
    .punkt { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 4px; }
    .messung { border-top: 1px solid var(--divider-color); padding-top: 10px; margin-top: 2px; }
    .messung .mt { display: flex; align-items: center; gap: 8px; font-weight: 600; }
    .balken { height: 8px; background: var(--secondary-background-color); border-radius: 4px; overflow: hidden; margin: 8px 0; }
    .balken > div { height: 100%; background: var(--primary-color); }
    .anleitung { font-size: 0.92em; line-height: 1.45; }
    .knoepfe { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 4px; }
    .knoepfe button { display: flex; align-items: center; gap: 4px; border: 1px solid var(--primary-color); border-radius: 18px;
      padding: 6px 14px; background: none; color: var(--primary-color); cursor: pointer; font: inherit; }
    .knoepfe button.haupt { background: var(--primary-color); color: var(--text-primary-color, #fff); }
    .knoepfe button.gefahr { border-color: var(--error-color, #db4437); color: var(--error-color, #db4437); }
    .meldung { font-size: 0.85em; color: var(--secondary-text-color); }
    details.hilfe { margin: 6px 0; }
    details.hilfe > summary { cursor: pointer; color: var(--primary-color); font-size: 0.9em; padding: 4px 0; list-style: none; }
    table.punkte td:first-child { width: 60%; }
    .leer { color: var(--secondary-text-color); padding: 8px 2px; }
    /* Mess-Solltemperatur als Kachel (nur_messtemperatur) – angelehnt an die Kachel-Karte von Home Assistant */
    ha-card.kachel { padding: 0; overflow: hidden; }
    .kachel .leer { padding: 12px; }
    .mt-kopf { display: flex; align-items: center; gap: 10px; padding: 10px; }
    .mt-symbol { flex: none; width: 36px; height: 36px; display: flex; align-items: center; justify-content: center; padding: 0;
      border: none; border-radius: 50%; background: none; color: var(--state-icon-color, #44739e); cursor: pointer; }
    .mt-symbol ha-icon { --mdc-icon-size: 24px; }
    .mt-text { flex: 1; min-width: 0; }
    .mt-name { font-size: var(--ha-font-size-m, 14px); font-weight: 500; line-height: 20px; letter-spacing: 0.1px; cursor: pointer;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .mt-wert { display: flex; align-items: center; font-size: var(--ha-font-size-s, 12px); line-height: 16px; letter-spacing: 0.4px; }
    button.frage { display: inline-flex; flex: none; padding: 6px; margin: -6px 0 -6px 2px; border: none; border-radius: 50%;
      background: none; color: var(--secondary-text-color); cursor: pointer; }
    button.frage:hover { background: var(--secondary-background-color); }
    button.frage.an { color: var(--primary-color); }
    button.frage ha-icon { --mdc-icon-size: 18px; }
    .mt-hilfe { margin: 0 12px 10px; padding: 8px 12px; border-radius: 10px; background: var(--secondary-background-color);
      font-size: 0.9em; line-height: 1.45; }
    .mt-hilfe p { margin: 4px 0; }
    .mt-hilfe ul { margin: 4px 0; padding-left: 18px; }
    .mt-hilfe li { margin: 3px 0; }
    details.pebs-hilfe { border: 1px dashed var(--divider-color); border-radius: 10px; padding: 6px 10px; margin: 6px 0; }
    details.pebs-hilfe > summary { cursor: pointer; list-style: none; display: flex; gap: 6px; align-items: center; color: var(--primary-color); font-size: 0.9em; font-weight: 500; }
    details.pebs-hilfe > summary ha-icon { --mdc-icon-size: 18px; flex: none; }
    details.pebs-hilfe .pebs-hilfe-pfeil { margin-left: auto; transition: transform .2s; }
    details.pebs-hilfe[open] .pebs-hilfe-pfeil { transform: rotate(180deg); }
    .pebs-hilfe-text { font-size: 0.88em; line-height: 1.45; padding-top: 6px; color: var(--primary-text-color); }
    .pebs-hilfe-text ul { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 5px; }
    .pebs-hilfe-text p { margin: 6px 0 0; }
    .pebs-hilfe-text b { font-weight: 600; }
    .mt-steuer { position: relative; display: flex; align-items: center; justify-content: space-between; height: 42px;
      margin: 0 12px 12px; border-radius: 12px; overflow: hidden; }
    .mt-steuer::before { content: ""; position: absolute; inset: 0; background: var(--disabled-color, #bdbdbd); opacity: 0.2;
      pointer-events: none; }
    .mt-steuer button { position: relative; width: 48px; height: 100%; display: flex; align-items: center; justify-content: center;
      border: none; background: none; color: var(--primary-text-color); cursor: pointer; }
    .mt-steuer button:disabled { color: var(--disabled-text-color, #bdbdbd); cursor: default; }
    .mt-steuer button ha-icon { --mdc-icon-size: 20px; }
    .mt-zahl { position: relative; font-size: var(--ha-font-size-m, 14px); font-weight: 500; }
  `;

  class HausanalyseKarte extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._offen = new Map();
      this._schluessel = "";
      this._laedt = false;
      this._verlauf = null;
      this._verlaufLaedt = false;
      this._verlaufFehler = "";
      this._nurBeendet = false;
      this._entwuerfe = new Map();
      this._spaeter = false;
      this._geraetMeldung = null;
      this._mt = null; // Mess-Solltemperatur nach − / +, bis Home Assistant den neuen Wert meldet
      this._mtUhr = null;
      this._mtFrist = null;
    }

    /** Wird gerade in ein Eingabefeld getippt? Dann nicht neu zeichnen (sonst ginge der Text verloren). */
    _tippt() {
      const aktiv = this.shadowRoot && this.shadowRoot.activeElement;
      return !!aktiv && (aktiv.tagName === "TEXTAREA" || (aktiv.tagName === "INPUT" && aktiv.type !== "file"));
    }

    static getStubConfig() {
      return { titel: "Hausanalyse" };
    }

    static getConfigElement() {
      return document.createElement(`${TYP}-editor`);
    }

    setConfig(config) {
      this._cfg = { messung: true, verlauf: true, ...(config || {}) };
      this._schluessel = "";
      if (this._hass) this._zeichnen();
    }

    getCardSize() {
      return this._cfg && this._cfg.nur_messtemperatur ? 2 : 8;
    }

    getGridOptions() {
      return this._cfg && this._cfg.nur_messtemperatur ? { columns: 6, rows: "auto", min_columns: 4 } : {};
    }

    set hass(hass) {
      this._hass = hass;
      const nurMt = !!(this._cfg && this._cfg.nur_messtemperatur);
      const teile = nurMt ? [MESSTEMP] : [STATUS, MESSUNG];
      if (!nurMt) {
        const s = hass.states[STATUS];
        for (const b of (s && s.attributes.bereiche) || []) teile.push(b.entity_id);
        const m = hass.states[MESSUNG];
        for (const p of (m && m.attributes.messpunkte) || []) if (p.fuehler) teile.push(p.fuehler);
      }
      const schluessel = teile.map((e) => (hass.states[e] ? hass.states[e].last_updated : "-")).join("|");
      if (schluessel !== this._schluessel) {
        this._schluessel = schluessel;
        if (this._tippt()) {
          this._spaeter = true;
          return;
        }
        this._zeichnen();
        // offener Verlauf: nach neuen Analysen nachladen (höchstens alle 10 Minuten)
        if (this._verlauf && this._istOffen("verlauf", false) && Date.now() - this._verlauf.geladen > 10 * 60 * 1000) {
          this._verlaufLaden(this._verlauf.tage);
        }
      }
    }

    _zustand(eid) {
      return this._hass && this._hass.states[eid];
    }

    _istOffen(k, standard) {
      return this._offen.has(k) ? this._offen.get(k) : standard;
    }

    async _verlaufLaden(tage) {
      if (this._verlaufLaedt || !this._hass) return;
      this._verlaufLaedt = true;
      this._verlaufFehler = "";
      this._zeichnen();
      try {
        const antwort = await this._hass.callWS({
          type: "call_service", domain: DOMAIN, service: "verlauf", service_data: { tage }, return_response: true,
        });
        const r = (antwort && antwort.response) || {};
        this._verlauf = { tage, eintraege: r.eintraege || [], gespeichert: r.gespeichert || 0, aeltester: r.aeltester, geladen: Date.now() };
      } catch (err) {
        this._verlaufFehler = err && err.message ? err.message : String(err);
      }
      this._verlaufLaedt = false;
      this._zeichnen();
    }

    async _dienst(name, daten) {
      try {
        await this._hass.callService(DOMAIN, name, daten || {});
        return true;
      } catch (err) {
        // eslint-disable-next-line no-alert
        alert(`Fehler: ${err && err.message ? err.message : err}`);
        return false;
      }
    }

    _zeichnen() {
      if (!this._hass || !this._cfg) return;
      if (this._cfg.nur_messtemperatur) {
        this.shadowRoot.innerHTML = `<style>${STIL}</style>${this._messtempHtml()}`;
        this._verbinden();
        return;
      }
      const status = this._zustand(STATUS);
      const cfg = this._cfg;
      let html = `<style>${STIL}</style><ha-card>`;
      if (!status) {
        html += `<div class="leer">peBs Hausanalyse Live ist noch nicht eingerichtet oder lädt gerade.</div></ha-card>`;
        this.shadowRoot.innerHTML = html;
        return;
      }
      const a = status.attributes || {};
      const st = status.state;
      if (!cfg.nur_messung) {
        const titel = cfg.titel || "Hausanalyse";
        const symbol = st === "alarm" ? "mdi:home-alert" : st === "warnung" ? "mdi:home-alert-outline" : st === "hinweis" ? "mdi:home-edit-outline" : "mdi:home-heart";
        html += `<div class="kopf"><ha-icon class="status" icon="${symbol}" style="color:${FARBE[st] || FARBE.info}"></ha-icon>`
          + `<div class="text"><div class="titel">${esc(titel)}</div><div class="zus">${esc(a.zusammenfassung || "Noch keine Analyse – die erste läuft kurz nach dem Start.")}</div>`
          + `<div class="stand">Stand ${esc(zeit(a.letzte_analyse))}${a.naechste_analyse ? ` · nächste ${esc(zeit(a.naechste_analyse))}` : ""}</div></div>`
          + `<button class="icon${this._laedt ? " dreht" : ""}" data-aktion="analysieren" title="Jetzt analysieren"><ha-icon icon="mdi:refresh"></ha-icon></button></div>`;
        html += this._hilfeAllgemein() + this._hilfeBefunde();
        const bereiche = ordnen(a.bereiche, cfg.bereiche, cfg.nur_auffaellig);
        if (!bereiche.length && cfg.nur_auffaellig) html += `<div class="leer">Nichts Auffälliges.</div>`;
        for (const b of bereiche) html += this._bereichHtml(b);
        if (cfg.verlauf !== false) html += this._verlaufHtml(a.bereiche);
      }
      const zeigeMessung = cfg.nur_messung || (cfg.messung !== false && !(Array.isArray(cfg.bereiche) && cfg.bereiche.length && !cfg.bereiche.includes("messung")));
      if (zeigeMessung) html += this._messungHtml();
      html += `</ha-card>`;
      this.shadowRoot.innerHTML = html;
      this._verbinden();
    }

    /* Zugeklappte Erklärung; ob offen oder zu, bleibt beim Neuzeichnen erhalten. Leere Punkte (false, "") fallen weg. */
    _hilfe(key, titel, punkte, nachsatz = "") {
      if (!this._hilfeOffen) {
        this._hilfeOffen = new Set();
        const wurzel = this.shadowRoot || this;
        // Der Klick merkt den neuen Zustand sofort (falls gleich neu gezeichnet wird), „toggle“ gleicht danach ab.
        if (typeof wurzel.addEventListener === "function") wurzel.addEventListener("click", (ev) => {
          const d = ev.target.closest ? ev.target.closest("summary")?.parentElement : null;
          if (d?.dataset?.hilfe) { if (d.open) this._hilfeOffen.delete(d.dataset.hilfe); else this._hilfeOffen.add(d.dataset.hilfe); }
        }, true);
        if (typeof wurzel.addEventListener === "function") wurzel.addEventListener("toggle", (ev) => {
          const d = ev.target;
          if (d?.dataset?.hilfe) { if (d.open) this._hilfeOffen.add(d.dataset.hilfe); else this._hilfeOffen.delete(d.dataset.hilfe); }
        }, true);
      }
      return `<details class="pebs-hilfe" data-hilfe="${key}"${this._hilfeOffen.has(key) ? " open" : ""}><summary><ha-icon icon="mdi:help-circle-outline"></ha-icon><span>${titel}</span><ha-icon class="pebs-hilfe-pfeil" icon="mdi:chevron-down"></ha-icon></summary><div class="pebs-hilfe-text"><ul>${punkte.filter(Boolean).map((p) => `<li>${p}</li>`).join("")}</ul>${nachsatz ? `<p>${nachsatz}</p>` : ""}</div></details>`;
    }

    _hilfeAllgemein() {
      return this._hilfe("allgemein", "Wichtig zu wissen", [
        "Jede Stunde analysiert die Integration das ganze Haus: Wärmepumpe, Heizkörper und Räume, Strom, PV und Akku, Wallbox und E-Auto, Haushaltsgeräte, Licht, Fenster und Messwerte. ⟳ startet sofort eine Analyse.",
        "Verglichen wird mit deinen eigenen Vortagen – wetterbereinigt – und mit ähnlichen Haushalten. Woher ein Vergleichswert kommt (z. B. Stromspiegel, Heizspiegel, Feldtest Wärmepumpen), steht beim Befund.",
        "Kosten rechnet die Analyse mit deinem Strompreis; wo Sonnenstrom im Spiel ist, mit der entgangenen Einspeisevergütung.",
        "Was an Zählern und Sensoren fehlt, wird ausgelassen. Welche genutzt werden, legst du unter Einstellungen → Geräte &amp; Dienste → peBs Hausanalyse Live → Konfigurieren fest.",
        "Bereiche mit Warnung oder Störung sind beim Öffnen aufgeklappt, die übrigen zu.",
      ]);
    }

    _hilfeBefunde() {
      return this._hilfe("befunde", "So funktioniert's", [
        "Jeder Befund hat eine Stufe – Info, Verbesserung, Prüfen, Störung – und sagt, was ist, was es kostet oder sparen würde, warum es so ist und was du tun kannst.",
        "<b>Antworten</b>: „So gewollt“ macht den Befund grün, er zählt nicht mehr als Problem. „Geändert“ blendet ihn 12 Stunden aus; besteht er danach noch, kommt er mit „besteht weiterhin“ zurück. Oder nur eine Notiz – jeweils mit Grund.",
        "Unter Haushaltsgeräte → „Gerätedaten und Typenschilder“ trägst du Hersteller, Modell und den Verbrauch laut Energielabel ein und fotografierst das Typenschild – dann vergleicht die Analyse das Gerät mit sich selbst. Das kleine Auge in einer Kachel blendet eine Messsteckdose, die kein echtes Gerät ist, für immer aus.",
        this._cfg.verlauf !== false ? "<b>Verlauf</b> zeigt alle Befunde mit Texten, Kosten und Antworten nach Tagen – auch die, die gerade nicht mehr angezeigt werden." : "",
      ]);
    }

    _hilfeMessung() {
      return this._hilfe("messung", "So funktioniert's", [
        "Mit Anlegefühlern an Vor- und Rücklauf misst die Integration, wie viel Wärme an jedem Heizkörper ankommt und ob ein Raum vom Flur-Heizkörper abhängt.",
        "Ablauf: Fühler koppeln und zuordnen (durch Anwärmen in der Hand), Flur-Test – Flur wie immer, dann zu, dann wieder auf, je mindestens 12 Stunden –, danach ein Rundgang über die übrigen Heizkörper. Die Anleitung hier führt Schritt für Schritt, die Knöpfe gehen jeweils weiter.",
        "Während der Messung stehen die Thermostate der gemessenen Heizkörper auf der Messtemperatur (Standard 24 °C), damit die Ventile offen sind. Am Ende wird alles zurückgestellt.",
        "Das Ergebnis zeigt je Heizkörper, wie die Vorlauftemperatur ankommt und wie groß die Spreizung ist – mit Urteil und Empfehlung.",
      ]);
    }

    _bereichHtml(b) {
      const sensor = this._zustand(b.entity_id);
      const attr = (sensor && sensor.attributes) || {};
      const status = b.status || "ok";
      const befunde = attr.befunde || [];
      const offen = this._istOffen(`b|${b.key}`, (RANG[status] ?? 0) >= RANG.warnung);
      const n = befunde.filter((x) => (RANG[x.stufe] ?? 0) >= RANG.hinweis).length;
      let html = `<details class="bereich"${offen ? " open" : ""} data-k="b|${esc(b.key)}"><summary>`
        + `<ha-icon icon="${esc(b.symbol || "mdi:circle")}" style="color:${FARBE[status] || FARBE.info}"></ha-icon>`
        + `<span class="mitte"><span class="name">${esc(b.name)}</span><span class="unter">${esc(b.zusammenfassung || "")}</span></span>`
        + (status !== "ok" && status !== "inaktiv" ? `<span class="chip" style="background:${FARBE[status]}">${n || ""} ${esc(STUFE_TEXT[status])}</span>` : "")
        + `<ha-icon class="pfeil" icon="mdi:chevron-double-down"></ha-icon></summary><div class="inhalt">`;
      const extra = attr.extra || {};
      if (attr.aktiv === false) {
        html += `<div class="leer">${esc(attr.zusammenfassung || "Nicht eingerichtet.")} In den Optionen der Integration einstellbar.</div>`;
        if (b.key === "geraete") html += this._ausgeblendetHtml(extra.geraete_ausgeblendet);
      } else {
        const kz = attr.kennzahlen || [];
        if (kz.length) {
          html += `<div class="kennzahlen">`;
          for (const k of kz) {
            // weitere Geräte (Messsteckdosen): lassen sich für immer ausblenden
            const geraet = b.key === "geraete" && String(k.key || "").startsWith("weitere_") ? String(k.key).slice(8) : "";
            html += `<div class="kz${geraet ? " mit-aus" : ""}">`
              + (geraet ? `<button class="kz-aus" data-aktion="geraet_ausblenden" data-geraet="${esc(geraet)}" data-name="${esc(k.name)}" `
                + `title="Gerät für immer ausblenden" aria-label="${esc(k.name)} ausblenden"><ha-icon icon="mdi:eye-off-outline"></ha-icon></button>` : "")
              + `<div class="n">${esc(k.name)}</div><div class="w">${esc(k.text)}</div>`
              + (k.vergleich ? `<div class="v">${esc(k.vergleich)}</div>` : "") + `</div>`;
          }
          html += `</div>`;
        }
        if (b.key === "heizung" && attr.extra && Array.isArray(attr.extra.raeume) && attr.extra.raeume.length) {
          html += this._raeumeHtml(attr.extra.raeume);
        }
        if (b.key === "waermepumpe" && extra.cop_vorlauf && Array.isArray(extra.cop_vorlauf.stufen) && extra.cop_vorlauf.stufen.length) {
          html += this._copVorlaufHtml(extra.cop_vorlauf);
        }
        if (b.key === "geraete") {
          const daten = Array.isArray(extra.geraete_daten) ? extra.geraete_daten : [];
          const aus = Array.isArray(extra.geraete_ausgeblendet) ? extra.geraete_ausgeblendet : [];
          if (daten.length || aus.length) html += this._geraeteHtml(daten, aus);
        }
        if (!befunde.length) html += `<div class="leer">Keine Befunde – alles im grünen Bereich.</div>`;
        for (const f of befunde) html += this._befundHtml(f);
      }
      return `${html}</div></details>`;
    }

    /** Gerätedaten je Gerät: Hersteller/Modell, Verbrauch laut Energielabel …, Foto vom Typenschild; weitere Geräte
     *  lassen sich für immer ausblenden, die ausgeblendeten stehen darunter. */
    _geraeteHtml(liste, ausgeblendet = []) {
      const eingetragen = liste.filter((g) => g.hersteller_modell || g.etikett_kwh || g.foto).length;
      let html = `<details class="hilfe geraete" data-k="geraete_daten"${this._istOffen("geraete_daten", false) ? " open" : ""}>`
        + `<summary>Gerätedaten und Typenschilder (${eingetragen} von ${liste.length} eingetragen)</summary>`;
      for (const g of liste) {
        const k = `g|${g.key}`;
        const wert = (feld) => (this._entwuerfe.has(`${k}|${feld}`) ? this._entwuerfe.get(`${k}|${feld}`)
          : g[feld] === null || g[feld] === undefined ? "" : String(g[feld]).replace(".", feld === "etikett_kwh" ? "," : "."));
        const bild = g.bild ? this._zustand(g.bild) : null;
        const bildUrl = g.foto && bild && bild.attributes && bild.attributes.entity_picture
          ? `${bild.attributes.entity_picture}${bild.attributes.entity_picture.includes("?") ? "&" : "?"}v=${encodeURIComponent(g.foto)}` : "";
        const kurzText = [g.hersteller_modell, g.etikett_kwh ? `Etikett ${zahlText(g.etikett_kwh)} ${g.einheit}` : "",
          g.foto ? "Foto ✓" : ""].filter(Boolean).join(" · ");
        const feld = (name, titel, platzhalter = "", zahl = false) =>
          `<label class="feld"><span>${esc(titel)}</span><input type="text" data-feld="${name}" data-k="${esc(k)}"`
          + `${zahl ? ' inputmode="decimal"' : ""} placeholder="${esc(platzhalter)}" value="${esc(wert(name))}"></label>`;
        html += `<details class="geraet" data-k="${esc(k)}"${this._istOffen(k, false) ? " open" : ""}><summary>`
          + `<span class="t">${esc(g.name)}</span><span class="euro">${esc(kurzText || "noch nichts eingetragen")}</span></summary>`
          + `<div class="koerper">`
          + (bildUrl ? `<a href="${esc(bildUrl)}" target="_blank" rel="noopener"><img class="typenschild" src="${esc(bildUrl)}" `
            + `alt="Typenschild ${esc(g.name)}"></a>` : "")
          + feld("hersteller_modell", "Hersteller und Modell", "wie auf dem Typenschild, z. B. Bosch KGV36VL32")
          + feld("art", "Art", g.key === "kuehlschrank" ? "z. B. Kühl-Gefrier-Kombi, 2 Türen, 300 l" : "")
          + (g.einheit ? feld("etikett_kwh", `Verbrauch laut Energielabel (${g.einheit})`, g.einheit_hilfe || "", true) : "")
          + feld("klasse", "Energieeffizienzklasse", "z. B. A++ (altes Label) oder D (neues Label)")
          + feld("baujahr", "Baujahr", "z. B. 2008", true)
          + feld("notiz", "Notiz")
          + `<div class="knoepfe klein">`
          + `<button data-aktion="geraet_speichern" data-geraet="${esc(g.key)}"><ha-icon icon="mdi:content-save-outline"></ha-icon>Speichern</button>`
          + `<label class="knopf"><input type="file" accept="image/*" capture="environment" data-typenschild="${esc(g.key)}" hidden>`
          + `<ha-icon icon="mdi:camera-outline"></ha-icon>${g.foto ? "Neu fotografieren" : "Typenschild fotografieren"}</label>`
          + `<label class="knopf"><input type="file" accept="image/*" data-typenschild="${esc(g.key)}" hidden>`
          + `<ha-icon icon="mdi:image-outline"></ha-icon>Foto auswählen</label>`
          + (g.ausblendbar ? `<button class="leise" data-aktion="geraet_ausblenden" data-geraet="${esc(g.key)}" data-name="${esc(g.name)}">`
            + `<ha-icon icon="mdi:eye-off-outline"></ha-icon>Ausblenden</button>` : "")
          + `</div>`
          + (this._geraetMeldung && this._geraetMeldung.key === g.key ? `<div class="meldung">${esc(this._geraetMeldung.text)}</div>` : "")
          + `</div></details>`;
      }
      html += `<p class="meldung">Das Typenschild sitzt beim Kühlschrank meist innen an der Seitenwand (oft hinter dem Gemüsefach), `
        + `bei Waschmaschine und Trockner in der Tür bzw. hinter der Klappe unten, beim Geschirrspüler am Türrand. Mit Hersteller und `
        + `Modell lässt sich der Verbrauch laut Energielabel in der EU-Datenbank EPREL nachschlagen.</p>`;
      return `${html}${this._ausgeblendetHtml(ausgeblendet)}</details>`;
    }

    /** Gerät für immer ausblenden (nach Rückfrage) oder wieder einblenden. */
    async _geraetAusblenden(key, name, einblenden = false) {
      // eslint-disable-next-line no-alert
      if (!einblenden && !confirm(ausblendenFrage(name || key))) return false;
      return this._dienst("geraet_ausblenden", einblenden ? { geraet: key, einblenden: true } : { geraet: key });
    }

    /** Für immer ausgeblendete Geräte – jedes lässt sich wieder einblenden. */
    _ausgeblendetHtml(liste) {
      if (!Array.isArray(liste) || !liste.length) return "";
      let html = `<details class="geraet" data-k="g_aus"${this._istOffen("g_aus", false) ? " open" : ""}><summary>`
        + `<span class="t">Ausgeblendete Geräte</span><span class="euro">${liste.length}</span></summary><div class="koerper">`
        + `<p class="meldung">Werden nicht ausgewertet und nicht angezeigt – auch nicht, wenn die Erkennung sie wieder vorschlägt. `
        + `Gerätedaten und Fotos bleiben gespeichert.</p>`;
      for (const g of liste) {
        const seit = datum(g.seit);
        html += `<div class="aus-zeile"><div class="t">${esc(g.name || g.key)}`
          + `<span class="wann">${esc(g.key)}${seit ? ` · seit ${esc(tagKurz(seit))}` : ""}</span></div>`
          + `<div class="knoepfe klein"><button data-aktion="geraet_einblenden" data-geraet="${esc(g.key)}">`
          + `<ha-icon icon="mdi:eye-outline"></ha-icon>Wieder einblenden</button></div></div>`;
      }
      return `${html}</div></details>`;
    }

    /** Meldung beim Gerät anzeigen; Erfolgsmeldungen verschwinden nach einer Weile wieder. */
    _meldung(key, text, dauer = 0) {
      this._geraetMeldung = { key, text };
      clearTimeout(this._meldungUhr);
      if (dauer) {
        this._meldungUhr = setTimeout(() => {
          this._geraetMeldung = null;
          if (this._tippt()) this._spaeter = true;
          else this._zeichnen();
        }, dauer);
      }
      if (this._tippt()) this._spaeter = true;
      else this._zeichnen();
    }

    async _typenschildHochladen(key, datei) {
      this._meldung(key, "Foto wird hochgeladen …");
      try {
        const bild = await verkleinern(datei);
        const antwort = await this._hass.fetchWithAuth(`/api/pebs_hausanalyse/typenschild/${encodeURIComponent(key)}`, {
          method: "POST", body: bild, headers: { "Content-Type": bild.type || "image/jpeg" },
        });
        const daten = await antwort.json().catch(() => ({}));
        if (antwort.ok) this._meldung(key, "Foto vom Typenschild gespeichert.", 15000);
        else this._meldung(key, `Hochladen fehlgeschlagen: ${daten.message || antwort.status}`);
      } catch (err) {
        this._meldung(key, `Hochladen fehlgeschlagen: ${err && err.message ? err.message : err}`);
      }
    }

    _raeumeHtml(raeume) {
      let html = `<table><tr><th>Raum</th><th>Ist</th><th>Soll</th><th>Wohlfühl 24 h</th></tr>`;
      for (const r of raeume) {
        const fmt = (x) => (x === null || x === undefined ? "–" : Number(x).toLocaleString("de-DE", { maximumFractionDigits: 1, minimumFractionDigits: 1 }));
        const farbe = FARBE[r.status] || FARBE.ok;
        html += `<tr><td><span class="punkt" style="background:${farbe}"></span>${esc(r.name)}${r.fenster_offen ? " 🪟" : ""}</td>`
          + `<td>${fmt(r.ist)} °C${r.geschaetzt ? "*" : ""}</td><td>${fmt(r.soll)} °C</td>`
          + `<td>${r.komfort_24h === null || r.komfort_24h === undefined ? "–" : Math.round(r.komfort_24h * 100) + " %"}</td></tr>`;
      }
      html += `</table>`;
      if (raeume.some((r) => r.geschaetzt)) html += `<div class="quelle">* am Thermostat gemessen (ohne Raumfühler)</div>`;
      return html;
    }

    /** Effizienz der Wärmepumpe je 5-K-Stufe Vorlauf (Heizbetrieb), relativ zur häufigsten Stufe. Absolute Arbeitszahlen
     *  zeigt die Tabelle bewusst nicht: Durchfluss × Spreizung ist nur eine Schätzung, das Verhältnis der Stufen bleibt aber gültig. */
    _copVorlaufHtml(e) {
      const fmt = (x, n = 1) => (x === null || x === undefined ? "–" : Number(x).toLocaleString("de-DE", { maximumFractionDigits: n, minimumFractionDigits: n }));
      let html = `<table><tr><th>Vorlauf</th><th>Heizbetrieb</th><th>Effizienz</th></tr>`;
      for (const s of e.stufen) {
        html += `<tr><td>${esc(s.von)}–${esc(s.bis)} °C</td><td>${fmt(s.stunden)} h</td><td>${Math.round(Number(s.relativ) * 100)} %</td></tr>`;
      }
      html += `</table><div class="quelle">Je Kelvin weniger Vorlauf ≈ ${fmt(e.prozent_je_k)} % mehr Effizienz – aus ${fmt(e.stunden, 0)} h `
        + `Heizbetrieb ohne Abtauen und Warmwasser, 100 % = häufigste Stufe`
        + (e.aussen === null || e.aussen === undefined ? "" : `, umgerechnet auf ${fmt(e.aussen)} °C draußen`)
        + ` (Wärme aus Durchfluss × Spreizung, ${esc(e.traeger)}).</div>`;
      return html;
    }

    /** Inhalt eines Befunds: Was ist los – was kostet es – warum – was tun – Vergleichswert – deine Antwort. */
    _befundKoerper(f) {
      let html = `<p>${esc(f.text)}</p>`;
      if (f.kosten) html += `<p><span class="lbl">Kosten: </span>${esc(f.kosten)}</p>`;
      if (f.warum) html += `<p><span class="lbl">Warum: </span>${esc(f.warum)}</p>`;
      if (f.tipp) html += `<p><span class="lbl">Tipp: </span>${esc(f.tipp)}</p>`;
      if (f.quelle) html += `<p class="quelle">Vergleichswert: ${esc(f.quelle)}</p>`;
      html += antwortText(f.antwort);
      return html;
    }

    _befundHtml(f) {
      const k = `f|${f.id}`;
      const offen = this._istOffen(k, false);
      const farbe = FARBE[f.stufe] || FARBE.info;
      const a = f.antwort || null;
      const entwurf = this._entwuerfe.has(f.id) ? this._entwuerfe.get(f.id) : ((a && a.notiz) || "");
      const knopf = (wert, icon, text) =>
        `<button data-aktion="antwort" data-id="${esc(f.id)}" data-wert="${wert}"><ha-icon icon="${icon}"></ha-icon>${text}</button>`;
      return `<details class="befund"${offen ? " open" : ""} data-k="${esc(k)}"><summary>`
        + `<ha-icon icon="${esc(f.symbol || "mdi:information-outline")}" style="color:${farbe}"></ha-icon>`
        + `<span class="t">${esc(f.titel)}</span>`
        + (a && a.art === "gewollt" ? `<span class="marke">gewollt</span>` : "")
        + (f.kosten_kurz ? `<span class="euro">${esc(f.kosten_kurz)}</span>` : "")
        + `</summary><div class="koerper">${this._befundKoerper(f)}`
        + `<div class="antwort"><textarea rows="2" data-entwurf="${esc(f.id)}" `
        + `placeholder="Grund oder Notiz (optional) – z. B. warum es so gewollt ist oder was du geändert hast">${esc(entwurf)}</textarea>`
        + `<div class="knoepfe klein">`
        + knopf("gewollt", "mdi:check", "So gewollt")
        + knopf("geaendert", "mdi:wrench-check-outline", "Geändert")
        + knopf("notiz", "mdi:note-edit-outline", "Nur Notiz speichern")
        + (a ? knopf("zuruecksetzen", "mdi:undo", "Antwort zurücknehmen") : "")
        + `</div></div>`
        + `<span class="aus" data-aktion="ausblenden" data-id="${esc(f.id)}">7 Tage ausblenden</span></div></details>`;
    }

    _verlaufHtml(bereiche) {
      const offen = this._istOffen("verlauf", false);
      const v = this._verlauf;
      const namen = Object.fromEntries((bereiche || []).map((b) => [b.key, b.name]));
      let html = `<details class="bereich verlauf"${offen ? " open" : ""} data-k="verlauf"><summary>`
        + `<ha-icon icon="mdi:history" style="color:var(--primary-color)"></ha-icon>`
        + `<span class="mitte"><span class="name">Verlauf</span><span class="unter">${esc(v
          ? `${v.eintraege.length} Befunde in den letzten ${v.tage} Tagen – auch die nicht mehr angezeigten`
          : "alle Befunde der letzten Tage mit allen Texten – auch die nicht mehr angezeigten")}</span></span>`
        + `<ha-icon class="pfeil" icon="mdi:chevron-double-down"></ha-icon></summary><div class="inhalt">`;
      if (this._verlaufFehler) html += `<div class="leer">Verlauf nicht abrufbar: ${esc(this._verlaufFehler)}</div>`;
      if (!v) return `${html}<div class="leer">${this._verlaufLaedt ? "Lädt …" : ""}</div></div></details>`;
      html += `<div class="filter">`
        + `<button class="${this._nurBeendet ? "" : "an"}" data-aktion="verlauf_filter" data-wert="alle">Alle</button>`
        + `<button class="${this._nurBeendet ? "an" : ""}" data-aktion="verlauf_filter" data-wert="beendet">Nur nicht mehr angezeigte</button>`
        + `<button data-aktion="verlauf_laden" data-wert="${v.tage}" title="Neu laden"><ha-icon icon="mdi:refresh"></ha-icon></button></div>`;
      const gruppen = verlaufGruppen(v.eintraege, new Date(), this._nurBeendet);
      if (!gruppen.length) html += `<div class="leer">Keine Befunde in diesem Zeitraum.</div>`;
      for (const g of gruppen) {
        html += `<div class="tag">${esc(g.titel)}</div>`;
        for (const e of g.eintraege) {
          const k = `v|${e.id}`;
          const farbe = FARBE[e.stufe] || FARBE.info;
          html += `<details class="befund"${this._istOffen(k, false) ? " open" : ""} data-k="${esc(k)}"><summary>`
            + `<ha-icon icon="${esc(e.symbol || "mdi:information-outline")}" style="color:${farbe}"></ha-icon>`
            + `<span class="t">${esc(e.titel)}<span class="wann">${esc(zeitraumText(e))}</span></span>`
            + (e.kosten_kurz ? `<span class="euro">${esc(e.kosten_kurz)}</span>` : "")
            + `</summary><div class="koerper">${this._befundKoerper(e)}`
            + `<p class="quelle">Bereich: ${esc(namen[e.bereich] || e.bereich || "")}</p></div></details>`;
        }
      }
      const mehr = VERLAUF_TAGE.find((t) => t > v.tage);
      html += `<div class="knoepfe">${mehr ? `<button data-aktion="verlauf_laden" data-wert="${mehr}">Ältere laden (${mehr} Tage)</button>` : ""}</div>`;
      html += `<div class="fuss">Gespeichert sind ${esc(v.gespeichert)} Einträge${v.aeltester ? ` seit ${esc(tagKurz(new Date(v.aeltester)))}` : ""}`
        + ` – ${this._verlaufLaedt ? "lädt …" : `Stand ${esc(uhr(new Date(v.geladen)))}`}.</div>`;
      return `${html}</div></details>`;
    }

    _messungHtml() {
      const s = this._zustand(MESSUNG);
      if (!s) return "";
      const v = s.attributes || {};
      const offen = this._istOffen("messung", ["zuordnung", "bereit", "messen", "warten", "zwischenergebnis"].includes(s.state) || !!this._cfg.nur_messung);
      let html = `<details class="bereich messung"${offen ? " open" : ""} data-k="messung"><summary>`
        + `<ha-icon icon="mdi:clipboard-pulse-outline" style="color:var(--primary-color)"></ha-icon>`
        + `<span class="mitte"><span class="name">${esc(v.titel || "Heizkörper-Messung")}</span>`
        + `<span class="unter">${esc(v.runde && v.runden_gesamt ? `Runde ${v.runde} von ${v.runden_gesamt}` : "geführte Messung mit Anlegefühlern")}</span></span>`
        + `<ha-icon class="pfeil" icon="mdi:chevron-double-down"></ha-icon></summary><div class="inhalt">`;
      html += this._hilfeMessung();
      if (typeof v.fortschritt === "number") {
        html += `<div class="balken"><div style="width:${Math.round(v.fortschritt * 100)}%"></div></div>`;
      }
      const knoepfe = (v.knoepfe || []).map(knopfDaten);
      const knopfHtml = () => {
        if (!knoepfe.length) return "";
        let k = `<div class="knoepfe">`;
        for (const b of knoepfe) {
          k += `<button class="${esc(b.art)}" data-aktion="messung" data-wert="${esc(b.aktion)}"><ha-icon icon="${esc(b.icon)}"></ha-icon>${esc(b.text)}</button>`;
        }
        return `${k}</div>`;
      };
      html += knopfHtml();
      html += `<div class="anleitung" data-markdown="anleitung"></div>`;
      const punkte = v.messpunkte || [];
      if (punkte.length) {
        html += `<table class="punkte"><tr><th>Messstelle</th><th>Fühler jetzt</th></tr>`;
        for (const p of punkte) {
          const st = p.fuehler ? this._zustand(p.fuehler) : null;
          const wert = st && !Number.isNaN(parseFloat(st.state)) ? `${parseFloat(st.state).toLocaleString("de-DE", { maximumFractionDigits: 1 })} °C` : "–";
          const name = st ? (st.attributes.friendly_name || p.fuehler) : "";
          html += `<tr><td>${p.fuehler ? "✅" : "⬜"} ${esc(p.text)}</td><td>${p.fuehler ? `<b>${esc(wert)}</b><br><small>${esc(name)}</small>` : "<small>noch offen</small>"}</td></tr>`;
        }
        html += `</table>`;
      }
      if (v.hilfe) {
        const hilfeOffen = this._istOffen("hilfe", false);
        html += `<details class="hilfe" data-k="hilfe"${hilfeOffen ? " open" : ""}><summary>Anleitung: koppeln und anbringen</summary>`
          + `<div class="anleitung" data-markdown="hilfe"></div></details>`;
      }
      if (v.meldung) html += `<div class="meldung">${esc(v.meldung)}</div>`;
      const erg = v.ergebnisse || [];
      if (erg.length) {
        html += `<table><tr><th>Heizkörper</th><th>Ergebnis</th></tr>`;
        for (const e of erg) {
          const farbe = URTEIL_FARBE[e.stufe] || FARBE.info;
          html += `<tr><td><span class="punkt" style="background:${farbe}"></span>${esc(e.heizkoerper)}<br><small>${esc(e.thermostat_name || "")}</small></td>`
            + `<td><b>${esc(e.titel)}</b><br><small>${esc(e.text)}</small>${e.empfehlung ? `<br><small><b>Tipp:</b> ${esc(e.empfehlung)}</small>` : ""}</td></tr>`;
        }
        html += `</table>`;
      }
      return `${html}</div></details>`;
    }

    /** Gewählten Wert verwerfen, sobald Home Assistant ihn meldet (oder die Frist abgelaufen ist). */
    _mtAbgleichen(s) {
      const zahl = parseFloat(s.state);
      if (this._mt !== null && !this._mtUhr && Number.isFinite(zahl) && Math.abs(zahl - this._mt) < 1e-6) {
        this._mt = null;
        clearTimeout(this._mtFrist);
        this._mtFrist = null;
      }
    }

    _messtempHtml() {
      const s = this._zustand(MESSTEMP);
      const name = this._cfg.titel || "Mess-Solltemperatur";
      if (!s) {
        return `<ha-card class="kachel"><div class="leer">${esc(name)}: nicht gefunden – ist peBs Hausanalyse Live eingerichtet?</div></ha-card>`;
      }
      this._mtAbgleichen(s);
      const a = s.attributes || {};
      const einheit = a.unit_of_measurement || "°C";
      const zahl = parseFloat(s.state);
      const istZahl = Number.isFinite(zahl);
      const wert = this._mt !== null ? this._mt : istZahl ? zahl : null;
      const anzeige = istZahl ? `${zahlDe(zahl, 1, 1)} ${einheit}` : s.state === "unavailable" ? "nicht verfügbar" : "unbekannt";
      const offen = this._istOffen("mt_hilfe", false);
      const min = a.min !== undefined && Number.isFinite(Number(a.min)) ? Number(a.min) : -Infinity;
      const max = a.max !== undefined && Number.isFinite(Number(a.max)) ? Number(a.max) : Infinity;
      const aus = wert === null;
      let html = `<ha-card class="kachel"><div class="mt-kopf">`
        + `<button class="mt-symbol" data-aktion="mt_info" title="Verlauf und Details"><ha-icon icon="${esc(this._cfg.icon || a.icon || "mdi:thermometer-check")}"></ha-icon></button>`
        + `<div class="mt-text"><div class="mt-name" data-aktion="mt_info">${esc(name)}</div>`
        + `<div class="mt-wert"><span>${esc(anzeige)}</span>`
        + `<button class="frage${offen ? " an" : ""}" data-aktion="mt_hilfe" aria-expanded="${offen}" aria-label="Erklärung ${offen ? "zuklappen" : "aufklappen"}" title="Was bewirkt das?">`
        + `<ha-icon icon="${offen ? "mdi:help-circle" : "mdi:help-circle-outline"}"></ha-icon></button></div></div></div>`;
      if (offen) html += `<div class="mt-hilfe">${messtempHilfe(a)}</div>`;
      html += `<div class="mt-steuer">`
        + `<button data-aktion="mt_stufe" data-wert="-1" title="Niedriger"${aus || wert <= min ? " disabled" : ""}><ha-icon icon="mdi:minus"></ha-icon></button>`
        + `<span class="mt-zahl">${aus ? "–" : `${esc(zahlDe(wert))} ${esc(einheit)}`}</span>`
        + `<button data-aktion="mt_stufe" data-wert="1" title="Höher"${aus || wert >= max ? " disabled" : ""}><ha-icon icon="mdi:plus"></ha-icon></button>`
        + `</div></ha-card>`;
      return html;
    }

    /** − / +: Wert sofort zeigen, erst nach einer kurzen Pause an Home Assistant senden (mehrmals tippen = ein Aufruf). */
    _mtStufe(richtung) {
      const s = this._zustand(MESSTEMP);
      if (!s || !this._hass) return;
      const basis = this._mt !== null ? this._mt : parseFloat(s.state);
      if (!Number.isFinite(basis)) return;
      const neu = stufe(basis, richtung, s.attributes || {});
      if (neu === basis) return;
      this._mt = neu;
      clearTimeout(this._mtFrist);
      this._mtFrist = null;
      clearTimeout(this._mtUhr);
      this._mtUhr = setTimeout(() => this._mtSenden(), 700);
      this._zeichnen();
    }

    async _mtSenden() {
      this._mtUhr = null;
      const wert = this._mt;
      if (wert === null || !this._hass) return;
      try {
        await this._hass.callService("number", "set_value", { entity_id: MESSTEMP, value: wert });
      } catch (err) {
        this._mt = null;
        this._zeichnen();
        // eslint-disable-next-line no-alert
        alert(`Fehler: ${err && err.message ? err.message : err}`);
        return;
      }
      // bis Home Assistant den neuen Wert meldet, den gewählten zeigen – höchstens 8 Sekunden
      this._mtFrist = setTimeout(() => {
        this._mtFrist = null;
        if (this._mt === wert && !this._mtUhr) {
          this._mt = null;
          this._zeichnen();
        }
      }, 8000);
      this._zeichnen();
    }

    async _verbinden() {
      const root = this.shadowRoot;
      root.querySelectorAll("input[data-typenschild]").forEach((eingabe) => {
        eingabe.addEventListener("change", () => {
          const datei = eingabe.files && eingabe.files[0];
          if (datei) this._typenschildHochladen(eingabe.dataset.typenschild, datei);
        });
      });
      root.querySelectorAll("textarea[data-entwurf], input[data-feld]").forEach((t) => {
        t.addEventListener("input", () => this._entwuerfe.set(t.dataset.entwurf || `${t.dataset.k}|${t.dataset.feld}`, t.value));
        t.addEventListener("blur", () => {
          // erst nach einem Klick auf „So gewollt“ & Co. neu zeichnen, sonst ginge der Klick ins Leere
          setTimeout(() => {
            if (this._spaeter && !this._tippt()) {
              this._spaeter = false;
              this._zeichnen();
            }
          }, 400);
        });
      });
      root.querySelectorAll("details[data-k]").forEach((d) => {
        d.addEventListener("toggle", () => {
          this._offen.set(d.dataset.k, d.open);
          if (d.dataset.k === "verlauf" && d.open && !this._verlauf) this._verlaufLaden(VERLAUF_TAGE[0]);
        });
      });
      root.querySelectorAll("[data-aktion]").forEach((el) => {
        el.addEventListener("click", async (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          const aktion = el.dataset.aktion;
          if (aktion === "analysieren") {
            this._laedt = true;
            el.classList.add("dreht");
            await this._dienst("analysieren");
            this._laedt = false;
            el.classList.remove("dreht");
          } else if (aktion === "ausblenden") {
            await this._dienst("befund_ausblenden", { befund_id: el.dataset.id, tage: 7 });
          } else if (aktion === "antwort") {
            const feld = el.closest(".antwort") && el.closest(".antwort").querySelector("textarea");
            const notiz = feld ? feld.value : this._entwuerfe.get(el.dataset.id) || "";
            el.disabled = true;
            await this._dienst("befund_beantworten", { befund_id: el.dataset.id, antwort: el.dataset.wert, notiz });
            this._entwuerfe.delete(el.dataset.id);
            el.disabled = false;
          } else if (aktion === "geraet_speichern") {
            const kasten = el.closest("details.geraet");
            const daten = { geraet: el.dataset.geraet };
            (kasten ? kasten.querySelectorAll("[data-feld]") : []).forEach((f) => { daten[f.dataset.feld] = f.value.trim(); });
            for (const z of ["etikett_kwh", "baujahr"]) {
              if (z in daten) {
                const n = parseFloat(String(daten[z]).replace(/\./g, z === "baujahr" ? "" : ".").replace(",", "."));
                daten[z] = Number.isFinite(n) ? n : 0;
              }
            }
            el.disabled = true;
            if (await this._dienst("geraet_angaben", daten)) {
              for (const s of [...this._entwuerfe.keys()]) if (s.startsWith(`g|${el.dataset.geraet}|`)) this._entwuerfe.delete(s);
              this._meldung(el.dataset.geraet, "Gerätedaten gespeichert.", 15000);
            }
            el.disabled = false;
          } else if (aktion === "geraet_ausblenden" || aktion === "geraet_einblenden") {
            el.disabled = true;
            await this._geraetAusblenden(el.dataset.geraet, el.dataset.name, aktion === "geraet_einblenden");
            el.disabled = false;
          } else if (aktion === "verlauf_laden") {
            await this._verlaufLaden(Number(el.dataset.wert) || VERLAUF_TAGE[0]);
          } else if (aktion === "verlauf_filter") {
            this._nurBeendet = el.dataset.wert === "beendet";
            this._zeichnen();
          } else if (aktion === "mt_hilfe") {
            this._offen.set("mt_hilfe", !this._istOffen("mt_hilfe", false));
            this._zeichnen();
          } else if (aktion === "mt_stufe") {
            this._mtStufe(Number(el.dataset.wert) || 0);
          } else if (aktion === "mt_info") {
            this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: MESSTEMP }, bubbles: true, composed: true }));
          } else if (aktion === "messung") {
            const wert = el.dataset.wert;
            // eslint-disable-next-line no-alert
            if (RUECKFRAGE[wert] && !confirm(RUECKFRAGE[wert])) return;
            el.disabled = true;
            await this._dienst("messung", { aktion: wert });
            el.disabled = false;
          }
        });
      });
      const ziele = root.querySelectorAll(".anleitung[data-markdown]");
      if (ziele.length) {
        const s = this._zustand(MESSUNG);
        const attr = (s && s.attributes) || {};
        const bereit = await markdownBereit();
        ziele.forEach((ziel) => {
          const text = attr[ziel.dataset.markdown] || "";
          if (bereit) {
            const md = document.createElement("ha-markdown");
            md.breaks = true;
            md.content = text;
            ziel.replaceChildren(md);
          } else {
            ziel.innerHTML = miniMarkdown(text);
          }
        });
      }
    }
  }

  class HausanalyseKarteEditor extends HTMLElement {
    setConfig(config) {
      this._cfg = { ...config };
      this._zeichnen();
    }

    set hass(hass) {
      this._hass = hass;
      if (this._form) this._form.hass = hass;
    }

    _zeichnen() {
      if (!this._form) {
        this._form = document.createElement("ha-form");
        this._form.computeLabel = (s) => ({
          titel: "Titel",
          bereiche: "Nur diese Bereiche (leer = alle)",
          nur_auffaellig: "Nur Bereiche mit Hinweisen zeigen",
          verlauf: "Verlauf der Befunde anzeigen",
          messung: "Heizkörper-Messung anzeigen",
          nur_messung: "Nur die Heizkörper-Messung zeigen",
          nur_messtemperatur: "Nur die Mess-Solltemperatur zeigen (Kachel mit Erklärung hinter „?“)",
        })[s.name] || s.name;
        this._form.addEventListener("value-changed", (ev) => {
          this._cfg = { ...this._cfg, ...ev.detail.value };
          this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._cfg }, bubbles: true, composed: true }));
        });
        this.appendChild(this._form);
      }
      this._form.schema = [
        { name: "titel", selector: { text: {} } },
        {
          name: "bereiche",
          selector: {
            select: {
              multiple: true,
              options: [
                { value: "waermepumpe", label: "Wärmepumpe" },
                { value: "heizung", label: "Räume & Heizkörper" },
                { value: "strom", label: "Strom & Verbrauch" },
                { value: "pv", label: "PV & Akku" },
                { value: "mobilitaet", label: "Wallbox & E-Auto" },
                { value: "geraete", label: "Haushaltsgeräte" },
                { value: "licht", label: "Licht" },
                { value: "fenster", label: "Fenster & Lüften" },
                { value: "messwerte", label: "Messwerte & Sensoren" },
                { value: "messung", label: "Heizkörper-Messung" },
              ],
            },
          },
        },
        { name: "nur_auffaellig", selector: { boolean: {} } },
        { name: "verlauf", selector: { boolean: {} } },
        { name: "messung", selector: { boolean: {} } },
        { name: "nur_messung", selector: { boolean: {} } },
        { name: "nur_messtemperatur", selector: { boolean: {} } },
      ];
      this._form.data = this._cfg;
      if (this._hass) this._form.hass = this._hass;
    }
  }

  if (!customElements.get(TYP)) customElements.define(TYP, HausanalyseKarte);
  if (!customElements.get(`${TYP}-editor`)) customElements.define(`${TYP}-editor`, HausanalyseKarteEditor);
  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === TYP)) {
    window.customCards.push({
      type: TYP,
      name: "peBs Hausanalyse",
      description: "Status, Befunde mit Kosten, Begründung und Tipp, Kennzahlen, Verlauf und die geführte Heizkörper-Messung der peBs Hausanalyse Live.",
      preview: false,
      documentationURL: "https://github.com/bryce2071/peBs-hausanalyse-live-ha",
    });
  }
  globalThis.hausanalyseKarte = {
    ordnen, miniMarkdown, esc, RANG, verlaufGruppen, zeitraumText, antwortText, zahlDe, stufe, messtempHilfe, ausblendenFrage,
    HausanalyseKarte,
  };
  console.info(`%c HAUSANALYSE-KARTE %c ${VERSION} `, "color:#fff;background:#43a047", "color:#43a047");
})();
