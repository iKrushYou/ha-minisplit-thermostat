/*
 * minisplit-thermostat-card: one card per Mini-split Thermostat, laid out like a
 * Home Assistant tile with these features: target -/+, a row of mode buttons and
 * a fan speed dropdown.
 *
 * Differences from the stock tile:
 *   - Heat/Cool is drawn half blue / half orange (cool and heat colors), both the
 *     icon and the active mode button, instead of Home Assistant's yellow.
 *   - The -/+ row hides itself while the Away preset is on (Away holds a fixed
 *     range), so one card replaces the Home/Away pair of tiles.
 *
 * Config:
 *   type: custom:minisplit-thermostat-card
 *   entity: climate.living_room_thermostat     # required
 *   name: Air conditioner                      # optional
 *   hvac_modes: [off, heat, cool, heat_cool, dry, fan_only]   # optional, order
 *   show_target: true                          # optional, default true
 *   show_target_when_away: false               # optional, default false
 *   show_fan: true                             # optional, default true
 *   hold_action: { action: navigate, navigation_path: /some/path }  # optional
 *
 * Tapping the header opens the thermostat's pop-up (more-info).
 */
const VERSION = "0.7.0";

const COOL = "var(--state-climate-cool-color, #2b9af9)";
const HEAT = "var(--state-climate-heat-color, #ff8100)";
const SPLIT = `linear-gradient(135deg, ${COOL} 46%, ${HEAT} 54%)`;
const SPLIT_SOFT =
  "linear-gradient(135deg, rgba(43, 154, 249, 0.2) 45%, rgba(255, 129, 0, 0.2) 55%)";

const MODES = {
  off: { icon: "mdi:power", color: "var(--state-climate-off-color, var(--disabled-color, #8a8a8a))" },
  heat: { icon: "mdi:fire", color: HEAT },
  cool: { icon: "mdi:snowflake", color: COOL },
  heat_cool: { icon: "mdi:sun-snowflake-variant", color: SPLIT },
  auto: { icon: "mdi:thermostat-auto", color: "var(--state-climate-auto-color, #008000)" },
  dry: { icon: "mdi:water-percent", color: "var(--state-climate-dry-color, #efbd07)" },
  fan_only: { icon: "mdi:fan", color: "var(--state-climate-fan_only-color, #00bcd4)" },
};
const DEFAULT_MODES = ["off", "heat", "cool", "heat_cool", "dry", "fan_only"];
const MODE_LABEL = {
  off: "Off", heat: "Heat", cool: "Cool", heat_cool: "Heat/Cool", auto: "Auto",
  dry: "Dry", fan_only: "Fan only",
};
const ACTION_ICON = {
  idle: "mdi:clock-outline", heating: "mdi:fire", cooling: "mdi:snowflake",
  drying: "mdi:water-percent", fan: "mdi:fan", preheating: "mdi:fire",
  defrosting: "mdi:snowflake-melt",
};
const ACTION_COLOR = {
  heating: HEAT, preheating: HEAT, cooling: COOL, drying: MODES.dry.color,
  fan: MODES.fan_only.color, defrosting: COOL,
};

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

class MinisplitThermostatCard extends HTMLElement {
  static getStubConfig(hass) {
    const ids = Object.keys(hass?.states || {}).filter((e) => e.startsWith("climate."));
    return { entity: ids.find((e) => e.endsWith("_thermostat")) || ids[0] || "climate.thermostat" };
  }

  setConfig(config) {
    if (!config?.entity || !String(config.entity).startsWith("climate.")) {
      throw new Error("minisplit-thermostat-card: 'entity' must be a climate entity");
    }
    this._config = { show_target: true, show_target_when_away: false, show_fan: true, ...config };
    this._pending = null; // targets being changed with -/+, sent after a pause
    this._key = null;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render(true);
  }

  set hass(hass) {
    this._hass = hass;
    this._render(false);
  }

  getCardSize() {
    return 4;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  get _stateObj() {
    return this._hass?.states[this._config?.entity];
  }

  // ---- helpers -------------------------------------------------------------

  _fmtAttr(st, attr, value) {
    try {
      if (this._hass.formatEntityAttributeValue) {
        return this._hass.formatEntityAttributeValue(st, attr, value);
      }
    } catch (e) { /* fall through */ }
    return String(value ?? st.attributes[attr] ?? "");
  }

  _fmtState(st) {
    try {
      if (this._hass.formatEntityState) return this._hass.formatEntityState(st);
    } catch (e) { /* fall through */ }
    return MODE_LABEL[st.state] || st.state;
  }

  _unit() {
    return this._hass?.config?.unit_system?.temperature || "\u00b0F";
  }

  _step(st) {
    return Number(st.attributes.target_temp_step) || (this._unit() === "\u00b0F" ? 1 : 0.5);
  }

  _targets(st) {
    const a = st.attributes;
    if (this._pending) return this._pending;
    if (a.temperature != null && a.temperature !== "") return { temperature: Number(a.temperature) };
    if (a.target_temp_low != null && a.target_temp_high != null) {
      return { target_temp_low: Number(a.target_temp_low), target_temp_high: Number(a.target_temp_high) };
    }
    return null;
  }

  _fmtTemp(v, st) {
    const step = this._step(st);
    const dec = step % 1 === 0 ? 0 : 1;
    return `${Number(v).toFixed(dec)} ${this._unit()}`;
  }

  _isAway(st) {
    return st.attributes.preset_mode === "away";
  }

  _fire(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { detail, bubbles: true, composed: true }));
  }

  // ---- render --------------------------------------------------------------

  _render(force) {
    if (!this._config || !this.shadowRoot) return;
    const st = this._stateObj;
    const key = st
      ? JSON.stringify([st.state, st.attributes, this._pending, st.last_updated])
      : "missing";
    if (!force && key === this._key) return;
    // Don't redraw under an open fan menu; the next update catches up.
    if (!force && this.shadowRoot.activeElement?.tagName === "SELECT") return;
    this._key = key;

    if (!st) {
      this.shadowRoot.innerHTML = `${this._style()}<ha-card><div class="warn">Entity not found: ${esc(this._config.entity)}</div></ha-card>`;
      return;
    }
    const a = st.attributes;
    const mode = st.state;
    const unavailable = mode === "unavailable" || mode === "unknown";
    const name = this._config.name || a.friendly_name || this._config.entity;
    const icon = a.icon || "mdi:thermostat";
    const modeInfo = MODES[mode];
    const iconColor = unavailable || mode === "off" ? "var(--state-climate-off-color, var(--disabled-color))" : modeInfo?.color || "var(--state-icon-color)";
    const split = mode === "heat_cool" || mode === "auto";

    // State line: mode · preset · current temperature
    const parts = [this._fmtState(st)];
    if (!unavailable && a.preset_mode) {
      parts.push(a.preset_mode === "none" ? "Home" : a.preset_mode === "away" ? "Away" : this._fmtAttr(st, "preset_mode"));
    }
    if (!unavailable && a.current_temperature != null) parts.push(this._fmtAttr(st, "current_temperature"));

    const action = a.hvac_action;
    const badge = !unavailable && mode !== "off" && action && ACTION_ICON[action]
      ? `<div class="badge" style="--badge-color:${ACTION_COLOR[action] || "var(--disabled-color, #8a8a8a)"}"><ha-icon icon="${ACTION_ICON[action]}"></ha-icon></div>`
      : "";

    // -/+ row
    let targetRow = "";
    const t = this._targets(st);
    const showTarget = this._config.show_target && !unavailable && t &&
      (!this._isAway(st) || this._config.show_target_when_away);
    if (showTarget) {
      if (t.temperature != null) {
        targetRow = `<div class="row target">${this._stepper("temperature", t.temperature, st)}</div>`;
      } else {
        targetRow = `<div class="row target range">${this._stepper("target_temp_low", t.target_temp_low, st, HEAT)}${this._stepper("target_temp_high", t.target_temp_high, st, COOL)}</div>`;
      }
    }

    // Mode buttons
    const supported = a.hvac_modes || [];
    const order = this._config.hvac_modes || DEFAULT_MODES;
    const modes = order.filter((m) => supported.includes(m));
    const modeRow = modes.length
      ? `<div class="row modes" role="radiogroup" aria-label="Mode">${modes
          .map((m) => {
            const on = m === mode;
            const bg = on ? MODES[m]?.color || "var(--primary-color)" : "transparent";
            return `<button class="mode ${on ? "on" : ""}" data-mode="${esc(m)}" role="radio" aria-checked="${on}" title="${esc(MODE_LABEL[m] || m)}" ${unavailable ? "disabled" : ""} style="--mode-bg:${bg}"><ha-icon icon="${MODES[m]?.icon || "mdi:thermostat"}"></ha-icon></button>`;
          })
          .join("")}</div>`
      : "";

    // Fan dropdown
    let fanRow = "";
    const fans = a.fan_modes || [];
    if (this._config.show_fan && fans.length) {
      const cur = a.fan_mode;
      const label = (f) => this._fmtAttr(st, "fan_mode", f);
      fanRow = `<div class="row fan"><label class="select">
          <ha-icon class="lead" icon="mdi:fan"></ha-icon>
          <span class="value">${esc(cur != null ? label(cur) : "—")}</span>
          <ha-icon class="caret" icon="mdi:menu-down"></ha-icon>
          <select aria-label="Fan speed" ${unavailable ? "disabled" : ""}>${fans
            .map((f) => `<option value="${esc(f)}" ${f === cur ? "selected" : ""}>${esc(label(f))}</option>`)
            .join("")}</select>
        </label></div>`;
    }

    this.shadowRoot.innerHTML = `${this._style()}
      <ha-card class="${unavailable ? "unavailable" : ""}">
        <div class="header" tabindex="0" role="button" aria-label="${esc(name)}">
          <div class="icon ${split && !unavailable ? "split" : ""}" style="--icon-color:${iconColor}">
            ${split && !unavailable ? `<span class="split-icon"></span>` : `<ha-icon icon="${esc(icon)}"></ha-icon>`}
            ${badge}
          </div>
          <div class="info">
            <div class="name">${esc(name)}</div>
            <div class="state">${esc(parts.join(" · "))}</div>
          </div>
        </div>
        <div class="features">${targetRow}${modeRow}${fanRow}</div>
      </ha-card>`;
    this._wire(st);
  }

  _stepper(attr, value, st, color) {
    const dot = color ? `<span class="dot" style="background:${color}"></span>` : "";
    return `<div class="stepper" data-attr="${attr}">
        <button class="step" data-dir="-1" aria-label="Lower"><ha-icon icon="mdi:minus"></ha-icon></button>
        <span class="tval">${dot}${esc(this._fmtTemp(value, st))}</span>
        <button class="step" data-dir="1" aria-label="Raise"><ha-icon icon="mdi:plus"></ha-icon></button>
      </div>`;
  }

  _wire(st) {
    const root = this.shadowRoot;
    const header = root.querySelector(".header");
    let holdTimer = null;
    let held = false;
    const hold = this._config.hold_action;
    header.addEventListener("pointerdown", () => {
      held = false;
      if (hold?.action === "navigate" && hold.navigation_path) {
        holdTimer = setTimeout(() => {
          held = true;
          history.pushState(null, "", hold.navigation_path);
          this._fire("location-changed", { replace: false });
        }, 500);
      }
    });
    const cancel = () => clearTimeout(holdTimer);
    header.addEventListener("pointerup", cancel);
    header.addEventListener("pointerleave", cancel);
    header.addEventListener("click", () => {
      if (!held) this._fire("hass-more-info", { entityId: this._config.entity });
    });
    header.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") this._fire("hass-more-info", { entityId: this._config.entity });
    });

    root.querySelectorAll("button.mode").forEach((b) =>
      b.addEventListener("click", () => {
        const m = b.dataset.mode;
        if (m === this._stateObj?.state) return;
        // Send a -/+ change still waiting for its pause first.
        if (this._pending) {
          clearTimeout(this._sendTimer);
          this._send();
        }
        this._hass.callService("climate", "set_hvac_mode", { entity_id: this._config.entity, hvac_mode: m });
      })
    );

    root.querySelectorAll(".stepper").forEach((s) => {
      const attr = s.dataset.attr;
      s.querySelectorAll("button.step").forEach((b) =>
        b.addEventListener("click", () => this._nudge(attr, Number(b.dataset.dir)))
      );
    });

    const sel = root.querySelector("select");
    if (sel) {
      sel.addEventListener("change", () => {
        this._hass.callService("climate", "set_fan_mode", { entity_id: this._config.entity, fan_mode: sel.value });
        sel.blur();
      });
      sel.addEventListener("blur", () => this._render(false));
    }
  }

  _nudge(attr, dir) {
    const st = this._stateObj;
    if (!st) return;
    const t = { ...this._targets(st) };
    const step = this._step(st);
    const a = st.attributes;
    const min = Number(a.min_temp ?? 45);
    const max = Number(a.max_temp ?? 95);
    let v = Math.round((Number(t[attr]) + dir * step) / step) * step;
    v = Math.min(max, Math.max(min, v));
    if (attr === "target_temp_low" && t.target_temp_high != null) v = Math.min(v, t.target_temp_high - step);
    if (attr === "target_temp_high" && t.target_temp_low != null) v = Math.max(v, t.target_temp_low + step);
    t[attr] = v;
    this._pending = t;
    this._render(true);
    clearTimeout(this._sendTimer);
    this._sendTimer = setTimeout(() => this._send(), 1000);
  }

  async _send() {
    const t = this._pending;
    if (!t) return;
    try {
      await this._hass.callService("climate", "set_temperature", { entity_id: this._config.entity, ...t });
    } finally {
      // Keep showing the sent value until the entity reports it.
      setTimeout(() => {
        if (this._pending === t) {
          this._pending = null;
          this._render(true);
        }
      }, 1500);
    }
  }

  _style() {
    const mask = `url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20viewBox%3D%220%200%2024%2024%22%3E%3Cpath%20d%3D%22M16.95%2C16.95L14.83%2C14.83C15.55%2C14.1%2016%2C13.1%2016%2C12C16%2C11.26%2015.79%2C10.57%2015.43%2C10L17.6%2C7.81C18.5%2C9%2019%2C10.43%2019%2C12C19%2C13.93%2018.22%2C15.68%2016.95%2C16.95M12%2C5C13.57%2C5%2015%2C5.5%2016.19%2C6.4L14%2C8.56C13.43%2C8.21%2012.74%2C8%2012%2C8A4%2C4%200%200%2C0%208%2C12C8%2C13.1%208.45%2C14.1%209.17%2C14.83L7.05%2C16.95C5.78%2C15.68%205%2C13.93%205%2C12A7%2C7%200%200%2C1%2012%2C5M12%2C2A10%2C10%200%200%2C0%202%2C12A10%2C10%200%200%2C0%2012%2C22A10%2C10%200%200%2C0%2022%2C12C22%2C6.47%2017.5%2C2%2012%2C2Z%22%2F%3E%3C%2Fsvg%3E")`;
    return `<style>
      :host { display: block; }
      ha-card { height: 100%; box-sizing: border-box; display: flex; flex-direction: column; }
      .warn { padding: 16px; color: var(--error-color); }
      .header { display: flex; align-items: center; gap: 10px; padding: 10px; cursor: pointer;
        border-radius: var(--ha-card-border-radius, 12px); outline: none; -webkit-tap-highlight-color: transparent; }
      .header:focus-visible { box-shadow: inset 0 0 0 2px var(--primary-color); }
      .icon { position: relative; flex: none; width: 36px; height: 36px; border-radius: 50%;
        display: flex; align-items: center; justify-content: center; color: var(--icon-color);
        --mdc-icon-size: 24px; }
      .icon::before { content: ""; position: absolute; inset: 0; border-radius: inherit;
        background: var(--icon-color); opacity: 0.2; }
      .icon.split::before { background: ${SPLIT_SOFT}; opacity: 1; }
      .icon ha-icon { position: relative; }
      .split-icon { position: relative; width: 24px; height: 24px; background: ${SPLIT};
        -webkit-mask: ${mask} center / 24px 24px no-repeat; mask: ${mask} center / 24px 24px no-repeat; }
      .badge { position: absolute; top: -3px; right: -3px; width: 16px; height: 16px; border-radius: 50%;
        background: var(--badge-color); color: #fff; display: flex; align-items: center; justify-content: center;
        --mdc-icon-size: 12px; box-shadow: 0 0 0 1.5px var(--card-background-color, var(--ha-card-background, #1c1c1c)); }
      .info { min-width: 0; flex: 1; }
      .name { font-size: 14px; font-weight: 500; line-height: 20px; color: var(--primary-text-color);
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis; letter-spacing: 0.1px; }
      .state { font-size: 12px; line-height: 16px; color: var(--primary-text-color); opacity: 0.9;
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis; letter-spacing: 0.4px; }
      .features { display: flex; flex-direction: column; gap: 12px; padding: 0 12px 12px; }
      .features:empty { display: none; }
      .row { display: flex; gap: 12px; }
      button { font: inherit; color: inherit; border: none; background: none; cursor: pointer; padding: 0;
        -webkit-tap-highlight-color: transparent; }
      button:disabled { cursor: default; opacity: 0.5; }
      .stepper, .modes, .select { height: 42px; border-radius: 12px; position: relative; overflow: hidden;
        background: rgba(var(--rgb-disabled-color, 138, 138, 138), 0.2); }
      .stepper { flex: 1; display: flex; align-items: center; justify-content: space-between; }
      .step { width: 48px; height: 100%; display: flex; align-items: center; justify-content: center;
        color: var(--primary-text-color); --mdc-icon-size: 20px; }
      .step:hover { background: rgba(var(--rgb-primary-text-color, 255, 255, 255), 0.05); }
      .tval { font-size: 14px; font-weight: 500; color: var(--primary-text-color); display: flex; align-items: center; gap: 6px; }
      .dot { width: 8px; height: 8px; border-radius: 50%; }
      .modes { display: flex; }
      .mode { flex: 1; height: 100%; display: flex; align-items: center; justify-content: center;
        border-radius: 12px; color: var(--primary-text-color); --mdc-icon-size: 20px;
        background: var(--mode-bg); transition: background 180ms ease-in-out, color 180ms ease-in-out; }
      .mode:not(.on):hover { background: rgba(var(--rgb-primary-text-color, 255, 255, 255), 0.05); }
      .mode.on { color: #fff; }
      .mode:focus-visible { box-shadow: inset 0 0 0 2px var(--primary-text-color); outline: none; }
      .select { flex: 1; display: flex; align-items: center; gap: 12px; padding: 0 12px; cursor: pointer;
        color: var(--primary-text-color); --mdc-icon-size: 20px; }
      .select .value { flex: 1; font-size: 14px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .select .lead { color: var(--state-climate-fan_only-color, #00bcd4); }
      .select select { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer;
        font-size: 16px; border: none; }
      .select:focus-within { box-shadow: inset 0 0 0 2px var(--primary-color); }
      ha-card.unavailable .info { opacity: 0.6; }
    </style>`;
  }
}

if (!customElements.get("minisplit-thermostat-card")) {
  customElements.define("minisplit-thermostat-card", MinisplitThermostatCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "minisplit-thermostat-card",
    name: "Mini-split thermostat",
    description: "Thermostat tile with target -/+, mode buttons (blue/orange Heat/Cool) and fan speed.",
    preview: true,
  });
  console.info(`%c minisplit-thermostat-card ${VERSION} `, "background:#ff8100;color:#fff");
}
