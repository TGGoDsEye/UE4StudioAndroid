// settings.js - theme, viewer, export, native tools, developer options (seeds/salts), cache, diagnostics.
import { call } from "../api.js";
import { h, icon, errorCard, fmtBytes, toast, seg } from "../ui.js";
import { CONFIG } from "/config.js";
import { state, setSetting, refreshHealth } from "../state.js";

const field = (label, control, hint) => h("div", { class: "field" }, h("div", {}, h("label", {}, label), hint ? h("div", { class: "muted small" }, hint) : null), control);
const mask = v => (v.length <= 6 ? "••••••" : v.slice(0, 3) + "•".repeat(Math.min(v.length - 5, 12)) + v.slice(-2));
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message || String(e), "err", 5000); } };

export async function render(root, _arg, ctx) {
  root.append(h("div", { class: "topbar" }, h("button", { class: "icon-btn", id: "btn-back", "aria-label": "Back", onclick: () => (history.length > 1 ? history.back() : (location.hash = "#/")) }, icon("back")), h("h1", { class: "grow" }, "Settings")));
  const S = state.settings, sc = state.schema;
  const set = (k, v) => guard(async () => { const r = await setSetting(k, v); if (r.restart_needed) toast("Restart ke baad lagu hoga", "warn"); })();

  // ---- appearance
  const bg = h("input", { type: "color", id: "viewer-bg", value: S.viewer_background, onchange: e => set("viewer_background", e.target.value) });
  const fpsOut = h("span", { class: "mono", id: "fps-out" }, String(S.fps));
  const fps = h("input", { type: "range", id: "fps", min: sc.fps.min, max: sc.fps.max, step: 5, value: S.fps, style: "max-width:200px",
    oninput: e => { fpsOut.textContent = e.target.value; }, onchange: e => set("fps", Number(e.target.value)) });
  root.append(h("div", { class: "card", id: "sec-appearance" }, h("h2", {}, "Appearance"),
    field("Theme", seg(sc.theme.choices.map(c => [c, c[0].toUpperCase() + c.slice(1)]), S.theme, v => set("theme", v), "theme")),
    field("Viewer background", bg), field("Viewer sensitivity", seg(sc.viewer_sensitivity.choices.map(c => [c, c[0].toUpperCase() + c.slice(1)]), S.viewer_sensitivity, v => set("viewer_sensitivity", v), "sensitivity"), "Rotate/zoom speed"),
    field("Resolution", h("select", { id: "resolution", onchange: e => set("resolution", e.target.value) }, sc.resolution.choices.map(c => h("option", { value: c, selected: c === S.resolution }, c))), "Viewer render resolution"),
    field("FPS limit", h("div", { class: "row gap" }, fps, fpsOut), "Viewer ka max frame rate")));
  // ---- export
  const animFps = h("select", { id: "anim-fps", onchange: e => set("animation_export.fps", Number(e.target.value)) }, [10, 15, 24, 30, 60].map(x => h("option", { value: x, selected: x === S["animation_export.fps"] }, x + " fps")));
  root.append(h("div", { class: "card", id: "sec-export" }, h("h2", {}, "Export"),
    field("Texture quality", seg([["highest", "Highest"], ["medium", "Medium"], ["low", "Low"]], S.texture_quality, v => set("texture_quality", v), "texture-quality"), "Highest = file ka sabse bada mip; medium/low = 1/2 level chhota"),
    field("Animation video FPS", animFps), field("Animation video quality", seg([["low", "Low"], ["medium", "Medium"], ["high", "High"]], S["animation_export.quality"], v => set("animation_export.quality", v), "anim-quality"))));

  // ---- native tools + developer + cache + diagnostics (health se)
  const tools = h("div", { class: "card", id: "sec-tools" }, h("h2", {}, "Native tools"));
  const dev = h("details", { class: "card", id: "dev-options" }, h("summary", {}, icon("gear"), "Developer option"));
  const cache = h("div", { class: "card", id: "sec-cache" });
  const diag = h("details", { class: "card", id: "sec-diag" }, h("summary", {}, icon("info"), "Diagnostics"));
  root.append(tools, dev, cache, diag,
    h("div", { class: "card", id: "sec-about" }, h("h2", {}, "About"), h("p", {}, `${CONFIG.appName} · developer ${CONFIG.developer}`), h("p", { class: "muted small" }, CONFIG.tagline)));

  async function drawTools(hl) {
    const NATIVE = [["native.sm4_lib", "libsm4tencent.so", "Tez SM4 decrypt (optional)"], ["native.libue4", "libUE4.so", "Oodle (compression 7) ke liye"], ["native.oodle_offset", "Oodle offset", "libUE4.so me offset (number)"],
      ["native.crn_dump", "crn_dump", "Crunch texture decoder"], ["native.acl_dump", "acl_dump", "Animation (ACL) decoder - anim play ke liye"]];
    tools.replaceChildren(h("h2", {}, "Native tools"), h("p", { class: "muted small" }, "Path badalne ke baad app restart karo."),
      ...NATIVE.map(([k, label, hint]) => {
        const inp = h("input", { id: "tool-" + k.split(".")[1], value: S[k] ?? "", placeholder: "path", style: "min-width:210px" });
        const st = hl.adapters[k.split(".")[1]];
        return field(label, h("div", { class: "row gap wrap" }, inp, st ? h("span", { class: "badge " + (st.ok ? "ok" : "bad"), title: st.hint || "" }, st.ok ? "ready" : "missing") : null,
          h("button", { onclick: () => set(k, inp.value.trim() === "" ? null : (k === "native.oodle_offset" ? Number(inp.value) : inp.value.trim())) }, "Save")), hint);
      }), h("p", { class: "muted small" }, (hl.notes || []).join(" · ")));
  }
  async function drawDev() {
    const k = await call("app.keys_show");
    let reveal = false;
    const draw = () => {
      const seeds = h("table", { id: "seed-table" }, h("tr", {}, h("th", {}, "#"), h("th", {}, "Seed"), h("th", {})),
        k.secret_list.map((v, i) => h("tr", { dataset: { i } }, h("td", {}, i), h("td", { class: "mono seed-val" }, reveal ? v : mask(v)),
          h("td", {}, i < k.default_secret_count ? h("span", { class: "badge" }, "default") : h("button", { class: "danger del-seed icon-btn", "aria-label": "delete", onclick: () => guard(async () => { await call("app.keys_delete_secret", { index: i }); await drawDev(); })() }, icon("trash", 16))))));
      const seedIn = h("input", { id: "seed-input", placeholder: "naya seed", style: "flex:1;min-width:160px" });
      const salts = h("table", { id: "salt-table" }, h("tr", {}, h("th", {}, "Layer"), h("th", {}, "Salt (key)"), h("th", {})),
        Object.entries(k.layer_keys).map(([layer, v]) => {
          const isDef = k.default_layers.includes(Number(layer)), over = k.overridden_layers.includes(Number(layer));
          return h("tr", { dataset: { layer } }, h("td", {}, layer), h("td", { class: "mono salt-val" }, reveal ? v : mask(v)),
            h("td", {}, isDef && !over ? h("span", { class: "badge" }, "default") : h("button", { class: "danger del-salt icon-btn", "aria-label": over ? "reset" : "delete",
              onclick: () => guard(async () => { await call("app.keys_delete_layer_key", { layer: Number(layer) }); await drawDev(); })() }, icon(over ? "refresh" : "trash", 16)), over ? h("span", { class: "badge warn" }, "override") : null));
        }));
      const layerIn = h("input", { id: "salt-layer", type: "number", placeholder: "layer", min: 0, style: "width:90px" }), keyIn = h("input", { id: "salt-key", placeholder: "key (20 ya 32 hex)", style: "flex:1;min-width:180px" });
      dev.replaceChildren(h("summary", {}, icon("gear"), "Developer option"),
        h("p", { class: "muted small" }, "Naye game update ke liye seeds/salts yahan add karo - app update nahi karni padegi. Default wale hat nahi sakte."),
        h("div", { class: "row between wrap" }, h("h3", {}, "Seeds"), h("button", { id: "btn-show-keys", onclick: () => { reveal = !reveal; draw(); } }, reveal ? "Hide values" : "Show all")),
        seeds, h("div", { class: "row gap wrap", style: "margin:8px 0" }, seedIn, h("button", { id: "btn-add-seed", class: "primary", onclick: () => guard(async () => { await call("app.keys_add_secret", { secret: seedIn.value }); toast("Seed add hua", "ok"); await drawDev(); })() }, icon("plus"), "Add")),
        h("h3", { style: "margin-top:14px" }, "Salts (layer keys)"), salts,
        h("div", { class: "row gap wrap", style: "margin-top:8px" }, layerIn, keyIn, h("button", { id: "btn-add-salt", class: "primary", onclick: () => guard(async () => { await call("app.keys_add_layer_key", { layer: layerIn.value, key: keyIn.value.trim() }); toast("Salt add hua", "ok"); await drawDev(); })() }, icon("plus"), "Add")));
    };
    draw();
  }
  function drawCache(hl) {
    cache.replaceChildren(h("h2", {}, "Cache"), h("p", { class: "muted small" }, "Viewer ke liye unpack hui files. Delete karna safe hai (index bachta hai)."),
      h("div", { class: "row between wrap" }, h("b", { id: "cache-size" }, fmtBytes(hl.cache_bytes)),
        h("button", { id: "btn-clear-cache", class: "danger", onclick: () => guard(async () => { if (!confirm("Cache khaali karu?")) return; const r = await call("app.cache_clear"); toast("Freed " + fmtBytes(r.freed_bytes), "ok"); await refresh(); })() }, icon("trash"), "Clear cache")));
  }
  function drawDiag(hl) {
    diag.replaceChildren(h("summary", {}, icon("info"), "Diagnostics"),
      h("table", { id: "adapters-table" }, h("tr", {}, h("th", {}, "Library"), h("th", {}, "Status"), h("th", {}, "Version / hint")),
        Object.entries(hl.adapters).map(([n, a]) => h("tr", {}, h("td", {}, n), h("td", {}, h("span", { class: "dot " + (a.ok ? "ok" : "bad") }), " ", a.ok ? "ok" : "missing"), h("td", { class: "small" }, a.ok ? (a.version || "") : (a.hint || ""))))),
      h("p", { class: "small" }, h("b", {}, "Modules: "), Object.entries(hl.modules).map(([n, v]) => `${n} ${v}`).join(", ")),
      Object.keys(hl.module_errors).length ? errorCard({ code: "failed", message: JSON.stringify(hl.module_errors) }) : null,
      hl.recent_errors.length ? h("pre", {}, JSON.stringify(hl.recent_errors, null, 1)) : null);
  }
  async function refresh() { const hl = await refreshHealth(); if (ctx.dead) return; await drawTools(hl); drawCache(hl); drawDiag(hl); }
  await refresh(); await drawDev();
}
