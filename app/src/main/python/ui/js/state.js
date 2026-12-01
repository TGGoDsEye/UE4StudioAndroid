// state.js - shared state (settings, health) + theme.
import { call } from "./api.js";

export const state = { settings: {}, schema: {}, health: null };

export async function loadSettings() {
  const [v, s] = await Promise.all([call("app.settings_get"), call("app.settings_schema")]);
  state.settings = v.values; state.schema = s.schema;
  applyTheme();
}

export function applyTheme() {
  const t = state.settings.theme || "dark";
  const eff = t === "system" ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : t;
  document.documentElement.dataset.theme = eff;
  document.documentElement.style.setProperty("--viewer-bg", state.settings.viewer_background || "#1a1a1a");
}

export async function setSetting(key, value) {
  const r = await call("app.settings_set", { key, value });
  state.settings[key] = r.value;
  applyTheme();
  window.dispatchEvent(new CustomEvent("settings", { detail: { key } }));
  return r;
}

export function viewerSettings() {
  const s = state.settings;
  return { background: s.viewer_background, sensitivity: s.viewer_sensitivity, resolution: s.resolution, fps: s.fps };
}

export async function refreshHealth() { state.health = await call("app.health"); return state.health; }
export const baseName = p => String(p || "").split("/").pop();
