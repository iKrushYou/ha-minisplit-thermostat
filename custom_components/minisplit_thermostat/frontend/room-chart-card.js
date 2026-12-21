/*
 * room-chart-card: a two-series room chart (e.g. temperature + humidity) with a
 * vertical hover line. Hovering (or dragging a finger) anywhere over the chart
 * picks the nearest point in time on every series, highlights those dots, and
 * shows their values in the big readouts at the top.
 *
 * Config (a subset of mini-graph-card's, so a card can be switched by changing
 * its type):
 *   type: custom:room-chart-card
 *   entities:                     # first = top left, second = top right
 *     - entity: sensor.x_temperature
 *       name: Temp                # optional
 *       color: "#e8873a"          # optional
 *     - sensor.x_humidity
 *   hours_to_show: 24             # default 24
 *   points_per_hour: 2            # default 2
 *   decimals: 0                   # default 0 (per entity too)
 *   line_width: 3                 # default 3
 *   height: 110                   # chart height in px, default 110
 *   show: { points: true, fill: true, extrema: false, name: false }
 *   name: Bathroom                # shown only with show.name
 *
 * Tapping a big readout opens that sensor's history (more-info) popup; a mouse
 * click on the chart opens the first sensor's.
 */
const DEFAULT_COLORS = ["#e8873a", "#5b8ed6", "#6dbf6a", "#c86ad1"];
const VERSION = "0.6.2";

const fmtTime = (ms, hass) => {
  const d = new Date(ms);
  const lang = hass?.locale?.language || navigator.language;
  const opts = { hour: "numeric", minute: "2-digit" };
  const now = new Date();
  if (d.toDateString() !== now.toDateString()) opts.weekday = "short";
  try {
    return d.toLocaleTimeString(lang, opts);
  } catch (e) {
    return d.toLocaleTimeString(undefined, opts);
  }
};

class RoomChartCard extends HTMLElement {
  setConfig(config) {
    if (!config || !Array.isArray(config.entities) || !config.entities.length) {
      throw new Error("room-chart-card: 'entities' is required");
    }
    const show = { points: true, fill: true, extrema: false, name: false, ...(config.show || {}) };
    this._config = {
      hours_to_show: 24,
      points_per_hour: 2,
      decimals: 0,
      line_width: 3,
      height: 110,
      ...config,
      show,
      entities: config.entities.map((e, i) => {
        const ent = typeof e === "string" ? { entity: e } : { ...e };
        ent.color = ent.color || ent.line_color || (config.line_color && config.line_color[i]) || DEFAULT_COLORS[i % DEFAULT_COLORS.length];
        return ent;
      }),
    };
    this._series = null;
    this._hover = null;
    this._lastFetch = 0;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._build();
    if (this._hass) this._fetch();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (!this._config) return;
    if (first || Date.now() - this._lastFetch > 5 * 60 * 1000) {
      this._fetch();
    } else {
      // Keep the newest point on the live state between fetches.
      let changed = false;
      this._config.entities.forEach((e, i) => {
        const v = parseFloat(hass.states[e.entity]?.state);
        const s = this._series?.[i];
        if (s && s.points.length && Number.isFinite(v) && s.points[s.points.length - 1].v !== v) {
          s.points[s.points.length - 1].v = v;
          changed = true;
        }
      });
      if (changed) this._draw();
    }
    this._renderHeader();
  }

  getCardSize() {
    return 3;
  }

  static getStubConfig(hass) {
    const sensors = Object.keys(hass.states).filter((e) => e.startsWith("sensor."));
    const t = sensors.find((e) => hass.states[e].attributes.device_class === "temperature");
    const h = sensors.find((e) => hass.states[e].attributes.device_class === "humidity");
    return { entities: [t, h].filter(Boolean) };
  }

  connectedCallback() {
    this._ro = this._ro || new ResizeObserver(() => this._draw());
    this._ro.observe(this);
    if (!this._timer) this._timer = setInterval(() => this._fetch(), 5 * 60 * 1000);
  }

  disconnectedCallback() {
    this._ro?.disconnect();
    clearInterval(this._timer);
    this._timer = null;
  }

  _build() {
    const c = this._config;
    this.shadowRoot.innerHTML = `
      <style>
        ha-card { overflow: hidden; position: relative; height: 100%; box-sizing: border-box; }
        .wrap { display: flex; flex-direction: column; height: 100%; }
        .name { padding: 12px 16px 0; font-size: 1.1em; color: var(--secondary-text-color); }
        .header { display: flex; justify-content: space-between; align-items: flex-start; padding: 16px 16px 0; position: relative; }
        .state { display: flex; align-items: baseline; line-height: 1; white-space: nowrap; }
        .state .v { font-size: 2.6em; font-weight: 300; color: var(--primary-text-color); }
        .state .u { font-size: 1.3em; opacity: .6; margin-left: 4px; }
        .state.right { text-align: right; }
        .state { cursor: pointer; border-radius: 8px; }
        .state:hover .v { opacity: .85; }
        .time { position: absolute; left: 50%; top: 22px; transform: translateX(-50%); font-size: .9em; color: var(--secondary-text-color); white-space: nowrap; opacity: 0; transition: opacity .1s; }
        .time.on { opacity: 1; }
        .chart { position: relative; flex: 1; min-height: ${c.height}px; margin-top: 8px; touch-action: pan-y; cursor: crosshair; }
        svg { position: absolute; inset: 0; width: 100%; height: 100%; display: block; overflow: visible; }
        .cursor { stroke: var(--secondary-text-color); stroke-width: 1; opacity: .7; }
        .hide { display: none; }
        .ext { font-size: 11px; fill: var(--secondary-text-color); }
      </style>
      <ha-card>
        <div class="wrap">
          ${c.show.name && c.name ? `<div class="name"></div>` : ""}
          <div class="header">
            <div class="state left"><span class="v"></span><span class="u"></span></div>
            <div class="time"></div>
            <div class="state right"><span class="v"></span><span class="u"></span></div>
          </div>
          <div class="chart"><svg></svg></div>
        </div>
      </ha-card>`;
    const nameEl = this.shadowRoot.querySelector(".name");
    if (nameEl) nameEl.textContent = c.name;
    const chart = this.shadowRoot.querySelector(".chart");
    const move = (ev) => this._onPointer(ev);
    chart.addEventListener("pointermove", move);
    chart.addEventListener("pointerdown", move);
    chart.addEventListener("pointerleave", () => this._setHover(null));
    chart.addEventListener("click", (ev) => {
      if (ev.pointerType === "mouse" || ev.pointerType === undefined || ev.pointerType === "") {
        if (matchMedia("(hover: hover)").matches) this._moreInfo(0);
      }
    });
    ["left", "right"].forEach((side, i) => {
      this.shadowRoot.querySelector(`.state.${side}`).addEventListener("click", (ev) => {
        ev.stopPropagation();
        this._moreInfo(i);
      });
    });
    chart.addEventListener("pointercancel", () => this._setHover(null));
    chart.addEventListener("pointerup", (ev) => {
      if (ev.pointerType !== "mouse") {
        clearTimeout(this._hoverTimer);
        this._hoverTimer = setTimeout(() => this._setHover(null), 2500);
      }
    });
  }

  _moreInfo(i) {
    const entityId = this._config?.entities[i]?.entity;
    if (!entityId) return;
    this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
  }

  async _fetch() {
    if (!this._hass || !this._config || this._fetching) return;
    this._fetching = true;
    this._lastFetch = Date.now();
    const c = this._config;
    const end = new Date();
    const start = new Date(end.getTime() - c.hours_to_show * 3600 * 1000);
    try {
      const res = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: start.toISOString(),
        end_time: end.toISOString(),
        entity_ids: c.entities.map((e) => e.entity),
        minimal_response: true,
        no_attributes: true,
        significant_changes_only: false,
      });
      this._series = c.entities.map((e) => this._bucket(res[e.entity] || [], start.getTime(), end.getTime(), e));
      this._draw();
      this._renderHeader();
    } catch (err) {
      console.warn("room-chart-card: history fetch failed", err);
    } finally {
      this._fetching = false;
    }
  }

  _bucket(raw, start, end, ent) {
    const c = this._config;
    const n = Math.max(2, Math.round(c.hours_to_show * c.points_per_hour));
    const step = (end - start) / n;
    const samples = [];
    for (const s of raw) {
      const v = parseFloat(s.s);
      const t = (s.lu ?? s.lc ?? 0) * 1000;
      if (Number.isFinite(v)) samples.push({ t: Math.max(t, start), v });
    }
    const points = [];
    let j = 0;
    let last = null;
    for (let i = 0; i < n; i++) {
      const b0 = start + i * step;
      const b1 = b0 + step;
      let sum = 0;
      let cnt = 0;
      while (j < samples.length && samples[j].t < b1) {
        if (samples[j].t >= b0) {
          sum += samples[j].v;
          cnt++;
        }
        last = samples[j].v;
        j++;
      }
      const v = cnt ? sum / cnt : last;
      if (v !== null) points.push({ t: b0 + step / 2, v });
    }
    const live = parseFloat(this._hass?.states[ent.entity]?.state);
    if (points.length && Number.isFinite(live)) {
      points[points.length - 1] = { t: end, v: live };
    }
    return { points, start, end };
  }

  _scale(i, h, pad) {
    const pts = this._series[i].points;
    let min = Math.min(...pts.map((p) => p.v));
    let max = Math.max(...pts.map((p) => p.v));
    if (max - min < 1) {
      const mid = (max + min) / 2;
      min = mid - 0.5;
      max = mid + 0.5;
    }
    return (v) => pad + (1 - (v - min) / (max - min)) * (h - 2 * pad);
  }

  _draw() {
    const svg = this.shadowRoot?.querySelector("svg");
    if (!svg || !this._series) return;
    const box = svg.getBoundingClientRect();
    const w = box.width;
    const h = box.height;
    if (!w || !h) return;
    const c = this._config;
    const pad = Math.max(6, c.line_width + 3);
    const t0 = this._series[0].start;
    const t1 = this._series[0].end;
    const x = (t) => ((t - t0) / (t1 - t0)) * w;
    this._geom = { w, h, x, t0, t1 };
    const ns = "http://www.w3.org/2000/svg";
    const el = (tag, attrs) => {
      const e = document.createElementNS(ns, tag);
      for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
      return e;
    };
    svg.textContent = "";
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    this._dots = [];
    // Draw in reverse so the first (left) series ends up on top.
    const order = this._series.map((_, i) => i).reverse();
    const layers = [];
    for (const i of order) {
      const s = this._series[i];
      if (s.points.length < 2) continue;
      const y = this._scale(i, h, pad);
      const color = c.entities[i].color;
      const xy = s.points.map((p) => [x(p.t), y(p.v)]);
      const d = xy.map(([a, b], k) => `${k ? "L" : "M"}${a.toFixed(1)},${b.toFixed(1)}`).join("");
      const g = el("g", {});
      if (c.show.fill) {
        g.appendChild(el("path", { d: `${d}L${xy[xy.length - 1][0]},${h}L${xy[0][0]},${h}Z`, fill: color, opacity: 0.15, stroke: "none" }));
      }
      g.appendChild(el("path", { d, fill: "none", stroke: color, "stroke-width": c.line_width, "stroke-linejoin": "round", "stroke-linecap": "round" }));
      if (c.show.points) {
        for (const [a, b] of xy) {
          g.appendChild(el("circle", { cx: a, cy: b, r: c.line_width * 0.8, fill: "var(--card-background-color, #1c1c1c)", stroke: color, "stroke-width": Math.max(1.5, c.line_width * 0.6) }));
        }
      }
      if (c.show.extrema) {
        const vals = s.points.map((p) => p.v);
        const dec = c.entities[i].decimals ?? c.decimals;
        const hi = el("text", { x: w - 4, y: y(Math.max(...vals)) - 4, "text-anchor": "end", class: "ext" });
        hi.textContent = Math.max(...vals).toFixed(dec);
        const lo = el("text", { x: w - 4, y: y(Math.min(...vals)) + 12, "text-anchor": "end", class: "ext" });
        lo.textContent = Math.min(...vals).toFixed(dec);
        g.append(hi, lo);
      }
      layers[i] = g;
      svg.appendChild(g);
    }
    this._cursor = el("line", { x1: 0, x2: 0, y1: 0, y2: h, class: "cursor hide" });
    svg.appendChild(this._cursor);
    this._hl = this._series.map((s, i) => {
      const dot = el("circle", { r: c.line_width * 1.6, fill: c.entities[i].color, stroke: "var(--card-background-color, #1c1c1c)", "stroke-width": 2, class: "hide" });
      svg.appendChild(dot);
      return dot;
    });
    this._yScales = this._series.map((s, i) => (s.points.length ? this._scale(i, h, pad) : null));
    if (this._hover !== null) this._setHover(this._hover);
  }

  _onPointer(ev) {
    if (!this._geom || !this._series) return;
    clearTimeout(this._hoverTimer);
    const rect = ev.currentTarget.getBoundingClientRect();
    const px = Math.min(Math.max(ev.clientX - rect.left, 0), rect.width);
    const t = this._geom.t0 + (px / this._geom.w) * (this._geom.t1 - this._geom.t0);
    this._setHover(t);
  }

  _nearest(points, t) {
    let best = null;
    let bd = Infinity;
    for (const p of points) {
      const d = Math.abs(p.t - t);
      if (d < bd) {
        bd = d;
        best = p;
      }
    }
    return best;
  }

  _setHover(t) {
    this._hover = t;
    const timeEl = this.shadowRoot.querySelector(".time");
    if (t === null || !this._geom) {
      this._cursor?.classList.add("hide");
      this._hl?.forEach((d) => d.classList.add("hide"));
      this._picked = null;
      timeEl?.classList.remove("on");
      this._renderHeader();
      return;
    }
    // Snap to the nearest point of the first series so both dots share one time.
    const ref = this._nearest(this._series[0].points, t) || { t };
    const snapT = ref.t;
    this._picked = this._series.map((s) => this._nearest(s.points, snapT));
    const cx = this._geom.x(snapT);
    this._cursor.setAttribute("x1", cx);
    this._cursor.setAttribute("x2", cx);
    this._cursor.classList.remove("hide");
    this._picked.forEach((p, i) => {
      const dot = this._hl[i];
      if (!p || !this._yScales[i]) return dot.classList.add("hide");
      dot.setAttribute("cx", this._geom.x(p.t));
      dot.setAttribute("cy", this._yScales[i](p.v));
      dot.classList.remove("hide");
    });
    if (timeEl) {
      timeEl.textContent = fmtTime(snapT, this._hass);
      timeEl.classList.add("on");
    }
    this._renderHeader();
  }

  _renderHeader() {
    if (!this.shadowRoot || !this._config) return;
    const sides = ["left", "right"];
    this._config.entities.slice(0, 2).forEach((e, i) => {
      const box = this.shadowRoot.querySelector(`.state.${sides[i]}`);
      if (!box) return;
      const st = this._hass?.states[e.entity];
      const dec = e.decimals ?? this._config.decimals;
      let v = this._picked?.[i]?.v;
      if (v === undefined || v === null) v = parseFloat(st?.state);
      box.querySelector(".v").textContent = Number.isFinite(v) ? v.toFixed(dec) : "—";
      box.querySelector(".u").textContent = e.unit ?? st?.attributes.unit_of_measurement ?? "";
    });
  }
}

if (!customElements.get("room-chart-card")) {
  customElements.define("room-chart-card", RoomChartCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "room-chart-card",
    name: "Room chart",
    description: "Temperature and humidity chart with a vertical hover line that updates both readouts.",
  });
  console.info(`%c room-chart-card ${VERSION} `, "background:#5b8ed6;color:#fff");
}
