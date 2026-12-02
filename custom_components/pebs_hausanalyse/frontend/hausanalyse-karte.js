/*
 * peBs Hausanalyse Live – Karte „hausanalyse-karte“
 *
 * Zeigt den Gesamtstatus, je Bereich (Wärmepumpe, Räume, Strom, PV, Wallbox, Geräte, Licht, Fenster, Messwerte) eine
 * aufklappbare Zeile mit Kennzahlen und Befunden (Was ist los – warum – was tun) und die geführte Heizkörper-Messung
 * mit Anleitung, Fortschritt, Knöpfen und Ergebnissen.
 *
 *   type: custom:hausanalyse-karte
 *   titel: Hausanalyse             # optional
 *   bereiche: [waermepumpe, heizung]   # optional, sonst alle
 *   nur_auffaellig: false          # nur Bereiche mit Hinweis/Warnung/Störung zeigen
 *   messung: true                  # Heizkörper-Messung anzeigen (Standard: ja)
 *   nur_messung: false             # nur die Heizkörper-Messung zeigen
 *
 * Wird von der Integration automatisch geladen – eine Ressource ist nicht nötig.
 */

(() => {
  const VERSION = "1.2.0";
  const TYP = "hausanalyse-karte";
  const DOMAIN = "pebs_hausanalyse";
  const STATUS = "sensor.hausanalyse_status";
  const MESSUNG = "sensor.hausanalyse_heizkoerper_messung";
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
    details.befund { border: none; margin: 4px 0; }
    details.befund > summary { display: flex; gap: 8px; align-items: flex-start; cursor: pointer; list-style: none; padding: 4px 0; }
    details.befund > summary ha-icon { --mdc-icon-size: 20px; flex: none; }
    details.befund > summary .t { flex: 1; }
    .befund .koerper { padding: 2px 0 6px 28px; font-size: 0.92em; line-height: 1.4; }
    .befund .koerper p { margin: 4px 0; }
    .befund .koerper .lbl { font-weight: 600; }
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
  `;

  class HausanalyseKarte extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._offen = new Map();
      this._schluessel = "";
      this._laedt = false;
    }

    static getStubConfig() {
      return { titel: "Hausanalyse" };
    }

    static getConfigElement() {
      return document.createElement(`${TYP}-editor`);
    }

    setConfig(config) {
      this._cfg = { messung: true, ...(config || {}) };
      this._schluessel = "";
      if (this._hass) this._zeichnen();
    }

    getCardSize() {
      return 8;
    }

    set hass(hass) {
      this._hass = hass;
      const teile = [STATUS, MESSUNG];
      const s = hass.states[STATUS];
      for (const b of (s && s.attributes.bereiche) || []) teile.push(b.entity_id);
      const m = hass.states[MESSUNG];
      for (const p of (m && m.attributes.messpunkte) || []) if (p.fuehler) teile.push(p.fuehler);
      const schluessel = teile.map((e) => (hass.states[e] ? hass.states[e].last_updated : "-")).join("|");
      if (schluessel !== this._schluessel) {
        this._schluessel = schluessel;
        this._zeichnen();
      }
    }

    _zustand(eid) {
      return this._hass && this._hass.states[eid];
    }

    _istOffen(k, standard) {
      return this._offen.has(k) ? this._offen.get(k) : standard;
    }

    async _dienst(name, daten) {
      try {
        await this._hass.callService(DOMAIN, name, daten || {});
      } catch (err) {
        // eslint-disable-next-line no-alert
        alert(`Fehler: ${err && err.message ? err.message : err}`);
      }
    }

    _zeichnen() {
      if (!this._hass || !this._cfg) return;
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
        const bereiche = ordnen(a.bereiche, cfg.bereiche, cfg.nur_auffaellig);
        if (!bereiche.length && cfg.nur_auffaellig) html += `<div class="leer">Nichts Auffälliges.</div>`;
        for (const b of bereiche) html += this._bereichHtml(b);
      }
      const zeigeMessung = cfg.nur_messung || (cfg.messung !== false && !(Array.isArray(cfg.bereiche) && cfg.bereiche.length && !cfg.bereiche.includes("messung")));
      if (zeigeMessung) html += this._messungHtml();
      html += `</ha-card>`;
      this.shadowRoot.innerHTML = html;
      this._verbinden();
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
      if (attr.aktiv === false) {
        html += `<div class="leer">${esc(attr.zusammenfassung || "Nicht eingerichtet.")} In den Optionen der Integration einstellbar.</div>`;
      } else {
        const kz = attr.kennzahlen || [];
        if (kz.length) {
          html += `<div class="kennzahlen">`;
          for (const k of kz) {
            html += `<div class="kz"><div class="n">${esc(k.name)}</div><div class="w">${esc(k.text)}</div>`
              + (k.vergleich ? `<div class="v">${esc(k.vergleich)}</div>` : "") + `</div>`;
          }
          html += `</div>`;
        }
        if (b.key === "heizung" && attr.extra && Array.isArray(attr.extra.raeume) && attr.extra.raeume.length) {
          html += this._raeumeHtml(attr.extra.raeume);
        }
        if (!befunde.length) html += `<div class="leer">Keine Befunde – alles im grünen Bereich.</div>`;
        for (const f of befunde) html += this._befundHtml(f);
      }
      return `${html}</div></details>`;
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

    _befundHtml(f) {
      const k = `f|${f.id}`;
      const offen = this._istOffen(k, false);
      const farbe = FARBE[f.stufe] || FARBE.info;
      let html = `<details class="befund"${offen ? " open" : ""} data-k="${esc(k)}"><summary>`
        + `<ha-icon icon="${esc(f.symbol || "mdi:information-outline")}" style="color:${farbe}"></ha-icon>`
        + `<span class="t">${esc(f.titel)}</span></summary><div class="koerper">`
        + `<p>${esc(f.text)}</p>`;
      if (f.warum) html += `<p><span class="lbl">Warum: </span>${esc(f.warum)}</p>`;
      if (f.tipp) html += `<p><span class="lbl">Tipp: </span>${esc(f.tipp)}</p>`;
      if (f.quelle) html += `<p class="quelle">Vergleichswert: ${esc(f.quelle)}</p>`;
      html += `<span class="aus" data-aktion="ausblenden" data-id="${esc(f.id)}">7 Tage ausblenden</span></div></details>`;
      return html;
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

    async _verbinden() {
      const root = this.shadowRoot;
      root.querySelectorAll("details[data-k]").forEach((d) => {
        d.addEventListener("toggle", () => this._offen.set(d.dataset.k, d.open));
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
          messung: "Heizkörper-Messung anzeigen",
          nur_messung: "Nur die Heizkörper-Messung zeigen",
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
        { name: "messung", selector: { boolean: {} } },
        { name: "nur_messung", selector: { boolean: {} } },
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
      description: "Status, Befunde mit Begründung und Tipp, Kennzahlen und die geführte Heizkörper-Messung der peBs Hausanalyse Live.",
      preview: false,
      documentationURL: "https://github.com/bryce2071/peBs-hausanalyse-live-ha",
    });
  }
  globalThis.hausanalyseKarte = { ordnen, miniMarkdown, esc, RANG };
  console.info(`%c HAUSANALYSE-KARTE %c ${VERSION} `, "color:#fff;background:#43a047", "color:#43a047");
})();
