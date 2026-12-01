// app.js - boot (splash + startup index sync), router.
import { CONFIG } from "/config.js";
import { job } from "./api.js";
import { h, errorCard, icon } from "./ui.js";
import { state, loadSettings, applyTheme } from "./state.js";
import * as home from "./screens/home.js";
import * as asset from "./screens/asset.js";
import * as settings from "./screens/settings.js";
import * as imp from "./screens/import.js";
import * as paks from "./screens/paks.js";

const app = document.getElementById("app");
window.__app = { state, ready: false, route: null, errors: [] };
window.addEventListener("error", e => window.__app.errors.push(String(e.message)));
window.addEventListener("unhandledrejection", e => window.__app.errors.push("unhandled: " + (e.reason && e.reason.message || e.reason)));
matchMedia("(prefers-color-scheme: light)").addEventListener("change", applyTheme);

let current = null;

function route() {
  const hash = decodeURIComponent(location.hash.replace(/^#/, "") || "/");
  if (hash === "/settings") return { name: "settings", mod: settings };
  if (hash === "/import") return { name: "import", mod: imp };
  if (hash === "/paks") return { name: "paks", mod: paks };
  if (hash.startsWith("/pak/")) return { name: "pak", mod: paks, arg: hash.slice(5) };
  if (hash.startsWith("/asset/")) return { name: "asset", mod: asset, arg: hash.slice(7) };
  return { name: "home", mod: home };
}

async function navigate() {
  if (current) {
    current.dead = true;
    current.cleanups.forEach(f => { try { f(); } catch { /* ignore */ } });
  }
  const r = route();
  const ctx = { dead: false, cleanups: [], onCleanup(f) { this.cleanups.push(f); } };
  current = ctx;
  window.__app.route = r.name;
  app.replaceChildren();
  window.scrollTo(0, 0);
  try {
    await r.mod.render(app, r.arg, ctx);
    if (!ctx.dead && r.name === "home") {
      const link = h("a", { class: "btn primary pak-library-link", href: "#/paks", id: "btn-pak-library" },
        icon("folder"), "Browse PAK library");
      app.insertBefore(link, app.firstChild);
    }
  } catch (e) {
    if (!ctx.dead) app.append(errorCard(e));
  }
  document.body.dataset.route = r.name;
}

async function boot() {
  const bar = h("i", { id: "splash-bar" });
  const msg = h("p", { class: "muted", id: "splash-msg" }, "Starting…");
  app.append(h("div", { class: "splash", id: "splash" },
    h("img", { src: "/assets/logo.svg", alt: "logo" }), h("h1", {}, CONFIG.appName),
    h("p", { class: "muted" }, CONFIG.tagline),
    h("p", { id: "splash-dev" }, "by ", h("b", {}, CONFIG.developer)),
    h("div", { class: "row gap wrap", style: "justify-content:center", id: "splash-socials" },
      CONFIG.socials.map(s => h("span", { class: "muted small" }, s.id + " " + s.handle))),
    h("div", { class: "progress" }, bar), msg));

  const t0 = performance.now();
  try {
    await loadSettings();
    msg.textContent = "PAK index update ho raha hai…";
    await job("app.startup", {}, p => {
      if (p && p.total) {
        bar.style.width = (100 * p.done / p.total) + "%";
        msg.textContent = `Index: ${p.done}/${p.total} ${p.label || ""}`;
      }
    });
    bar.style.width = "100%";
  } catch (e) {
    app.replaceChildren(h("div", { class: "splash", id: "splash-error" },
      errorCard(e, [h("button", { class: "primary", onclick: () => location.reload() }, "Retry")])));
    return;
  }
  const wait = 700 - (performance.now() - t0);
  if (wait > 0) await new Promise(resolve => setTimeout(resolve, wait));
  window.addEventListener("hashchange", navigate);
  await navigate();
  window.__app.ready = true;
}

boot();
