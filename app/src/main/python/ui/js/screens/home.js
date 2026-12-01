// home.js - main screen: socials, status, search, categories, results.
import { call, job } from "../api.js";
import { h, icon, errorCard, fmtBytes, toast } from "../ui.js";
import { CONFIG } from "/config.js";
import { state, refreshHealth } from "../state.js";

const enc = encodeURIComponent;
const CAT_ICON = { Models: "cube", Textures: "image", Animations: "film", Skeletons: "bone", Audio: "wave", Materials: "cube", Files: "doc" };

export function socialsRow() {
  return h("div", { class: "socials", id: "socials" }, CONFIG.socials.map(s =>
    h("a", { class: "social", id: "social-" + s.id, href: s.url, target: "_blank", rel: "noopener noreferrer", title: s.id }, icon(s.id, 18), h("span", {}, s.handle))));
}

export async function render(root, _arg, ctx) {
  root.append(socialsRow(),
    h("div", { class: "topbar" }, h("h1", {}, h("img", { src: "/assets/logo.svg", alt: "" }), CONFIG.appName),
      h("button", { class: "icon-btn", id: "btn-settings", "aria-label": "Settings", onclick: () => (location.hash = "#/settings") }, icon("gear", 22))));
  const status = h("div", { id: "status-card" }); const chips = h("div", { class: "chips", id: "chips" }); const results = h("div", { class: "list", id: "results" });
  const input = h("input", { id: "search-input", type: "search", placeholder: "Asset ka naam search karo…", autocomplete: "off", spellcheck: "false" });
  root.append(status, h("div", { class: "searchbox" }, icon("search"), input), chips, results);
  const saved = state.home || (state.home = { q: "", category: null, scroll: 0 });          // asset se wapas aane par wahi list/scroll
  let q = saved.q, category = saved.category, offset = 0, types = null, timer = 0, busy = false;
  input.value = q;
  ctx.onCleanup(() => { saved.scroll = window.scrollY; });

  const item = (o) => h("button", { class: "item", dataset: { id: o.id, cls: o.cls || "" }, onclick: () => (location.hash = "#/asset/" + enc(o.id)) },
    icon(CAT_ICON[o.category] || "doc"), h("div", { class: "grow" }, h("div", { class: "t" }, o.title), h("div", { class: "s" }, o.sub)));

  async function drawStatus() {
    let hl, ty;
    try { [hl, ty] = await Promise.all([refreshHealth(), call("pak.types")]); } catch (e) { status.replaceChildren(errorCard(e)); return; }
    if (ctx.dead) return; types = ty;
    const s = hl.stats, bar = h("i", { id: "cls-bar" }), prog = h("div", { class: "progress", id: "cls-progress", hidden: true }, bar);
    const btn = (id, label, ic, fn) => h("button", { id, onclick: fn }, icon(ic), label);
    if (!s.paks) {
      status.replaceChildren(h("div", { class: "card", id: "empty-state" }, h("h2", {}, icon("folder"), " Koi PAK nahi mila"),
        h("p", { class: "muted" }, "Apni .pak files is folder me rakho ya Import se add karo:"), h("p", { class: "mono" }, hl.paths.pak),
        h("div", { class: "row gap wrap" }, h("a", { class: "btn primary", id: "btn-import", href: "#/import" }, icon("upload"), "PAK import"), btn("btn-rescan", "Rescan", "refresh", rescan))));
      chips.replaceChildren(); return;
    }
    const pending = hl.classification_pending;
    status.replaceChildren(h("div", { class: "card", id: "status" },
      h("div", { class: "row between wrap" }, h("b", { id: "status-line" }, `${s.paks} PAK · ${s.files.toLocaleString()} files · ${s.packages.toLocaleString()} packages`),
        h("span", { class: "badge " + (pending ? "warn" : "ok"), id: "cls-badge" }, pending ? `${ty.classified}/${ty.total} classified` : "classified")),
      prog, hl.warnings.length ? h("p", { class: "muted small" }, hl.warnings.join(" · ")) : null,
      h("div", { class: "row gap wrap", style: "margin-top:8px" }, btn("btn-rescan", "Rescan", "refresh", rescan),
        pending ? btn("btn-classify", `Classify (${pending})`, "check", () => classify(bar, prog)) : null,
        h("a", { class: "btn", id: "btn-import", href: "#/import" }, icon("upload"), "PAK import"))));
    drawChips();
  }
  async function rescan(e) {
    e.currentTarget.disabled = true;
    try { const r = await job("pak.sync", {}); toast(`Sync: +${r.added.length} / ~${r.updated.length} / -${r.removed.length}` + (r.failed.length ? ` · ${r.failed.length} fail` : ""), r.failed.length ? "warn" : "ok"); }
    catch (er) { toast(er.message, "err"); }
    await drawStatus(); run();
  }
  async function classify(bar, prog) {
    prog.hidden = false;
    try { const r = await job("pak.classify", { seconds: 600 }, p => { if (p && p.total) bar.style.width = (100 * p.done / p.total) + "%"; }); toast(`Classified ${r.done}` + (r.failed ? `, ${r.failed} fail` : ""), "ok"); }
    catch (er) { toast(er.message, "err"); }
    await drawStatus(); run();
  }
  function drawChips() {
    if (!types || !types.classified) { chips.replaceChildren(); return; }
    const cats = Object.entries(types.categories).sort((a, b) => b[1] - a[1]);
    chips.replaceChildren(h("button", { class: "chip" + (category === null ? " on" : ""), dataset: { cat: "" }, onclick: () => pick(null) }, "All"),
      ...cats.map(([c, n]) => h("button", { class: "chip" + (category === c ? " on" : ""), dataset: { cat: c }, onclick: () => pick(c) }, c, h("span", { class: "n" }, n))));
  }
  function pick(c) { category = c; saved.category = c; offset = 0; drawChips(); run(); }

  async function run(more = false) {
    if (busy) return; busy = true;
    try {
      if (!more) { offset = 0; results.replaceChildren(); }
      if (!q.trim() && !category) { results.replaceChildren(h("p", { class: "muted", id: "hint" }, types && types.classified ? "Category chuno ya search karo." : "Search karo (classification ke bina bhi chalta hai).")); return; }
      if (category) {
        const d = await call("pak.browse", { category, q: q.trim() || undefined, offset, limit: 50 }); if (ctx.dead) return;
        d.items.forEach(i => results.append(item({ id: i.pkg, cls: i.cls, category: i.category, title: i.name, sub: `${i.cls} · ${i.pak} · ${fmtBytes(i.size)}` })));
        offset += d.items.length;
        document.getElementById("more")?.remove();
        if (offset < d.total) results.append(h("button", { id: "more", onclick: () => run(true) }, `Aur dikhao (${d.total - offset})`));
        if (!d.total) results.append(h("p", { class: "muted", id: "no-results" }, "Kuch nahi mila."));
      } else {
        const d = await call("pak.search", { q: q.trim(), limit: 100 }); if (ctx.dead) return;
        d.hits.forEach(x => results.append(item({ id: x.pkg || x.path, cls: x.cls, category: x.category, title: x.path.split("/").pop(), sub: `${x.cls || x.category || x.ext || "file"} · ${x.pak} · ${fmtBytes(x.size)}` })));
        if (!d.count) results.append(h("p", { class: "muted", id: "no-results" }, "Kuch nahi mila."));
      }
    } catch (e) { results.replaceChildren(errorCard(e)); } finally { busy = false; }
  }
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { q = input.value; saved.q = q; run(); }, 250); });
  ctx.onCleanup(() => clearTimeout(timer));
  await drawStatus(); await run();
  if (!ctx.dead && saved.scroll) window.scrollTo(0, saved.scroll);
}
