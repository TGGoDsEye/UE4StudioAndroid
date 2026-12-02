// import.js - PAK import (upload) + PAK list + rescan.
import { call, job, upload, ApiError } from "../api.js";
import { h, icon, errorCard, fmtBytes, toast } from "../ui.js";
import { refreshHealth } from "../state.js";

export async function render(root, _arg, ctx) {
  root.append(h("div", { class: "topbar" }, h("button", { class: "icon-btn", id: "btn-back", "aria-label": "Back", onclick: () => (history.length > 1 ? history.back() : (location.hash = "#/")) }, icon("back")), h("h1", { class: "grow" }, "PAK import")));
  const info = h("div", { id: "import-info" }); const list = h("div", { id: "pak-list" }); const out = h("div", { id: "upload-out" });
  const file = h("input", { type: "file", id: "pak-file", accept: ".pak", multiple: true, style: "display:none" });
  const pick = h("button", { class: "primary", id: "btn-pick" }, icon("upload"), "PAK files chuno");
  pick.addEventListener("click", () => file.click());
  const rescanBtn = h("button", { id: "btn-rescan" }, icon("refresh"), "Rescan");
  root.append(info, h("div", { class: "card" }, h("h2", {}, "Import"), h("p", { class: "muted small" }, "Device se .pak files chuno - ye PAK folder me copy hoti hain, phir index update hota hai. (Badi PAK me waqt lagega.)"),
    h("div", { class: "row gap wrap" }, pick, rescanBtn), file, out), list);

  async function draw() {
    let hl, pk;
    try { [hl, pk] = await Promise.all([refreshHealth(), call("pak.paks")]); } catch (e) { list.replaceChildren(errorCard(e)); return; }
    if (ctx.dead) return;
    info.replaceChildren(h("div", { class: "card" }, h("b", {}, "PAK folder"), h("p", { class: "mono", id: "pak-path" }, hl.paths.pak), h("p", { class: "muted small" }, "OUTPUT: " + hl.paths.output)));
    list.replaceChildren(h("div", { class: "card" }, h("h2", {}, `Indexed PAK (${pk.paks.length})`),
      pk.paks.length ? h("table", { id: "pak-table" }, h("tr", {}, h("th", {}, "PAK"), h("th", {}, "Size"), h("th", {}, "Files"), h("th", {}, "Status")),
        pk.paks.map(p => h("tr", { dataset: { name: p.name } }, h("td", { class: "mono" }, p.name), h("td", {}, fmtBytes(p.size)), h("td", {}, p.nfiles),
          h("td", {}, p.error ? h("span", { class: "badge bad", title: p.error }, "error") : h("span", { class: "badge ok" }, "ok"), p.variant === "tolerant" ? h("span", { class: "badge warn", title: "repack kiya hua PAK" }, "tolerant") : null,
            p.error ? h("div", { class: "muted small" }, p.error) : null)))) : h("p", { class: "muted" }, "Abhi koi PAK nahi.")));
  }
  async function sync() {
    const r = await job("pak.sync", {});
    toast(`Sync: +${r.added.length} / -${r.removed.length}` + (r.failed.length ? ` · ${r.failed.length} fail` : ""), r.failed.length ? "warn" : "ok");
    await draw();
  }
  rescanBtn.addEventListener("click", async () => { rescanBtn.disabled = true; try { await sync(); } catch (e) { toast(e.message, "err"); } finally { rescanBtn.disabled = false; } });
  file.addEventListener("change", async () => {
    const files = [...file.files]; out.replaceChildren();
    for (const f of files) {
      const bar = h("i"), row = h("div", { class: "upload-row", dataset: { name: f.name } }, h("div", { class: "row between" }, h("span", { class: "mono" }, f.name), h("span", { class: "muted small", id: "up-pct" }, "0%")), h("div", { class: "progress" }, bar));
      out.append(row);
      try {
        await upload("pak", f, f.name, (a, b) => { bar.style.width = (100 * a / b) + "%"; row.querySelector("#up-pct").textContent = Math.round(100 * a / b) + "%"; });
        row.append(h("div", { class: "badge ok" }, "uploaded " + fmtBytes(f.size)));
      } catch (e) {
        row.append(e.code === "exists" ? h("div", { class: "row gap wrap" }, h("span", { class: "badge warn" }, "pehle se hai"),
          h("button", { class: "overwrite", onclick: async ev => { ev.target.disabled = true; try { await upload("pak", f, f.name, null, true); ev.target.replaceWith(h("span", { class: "badge ok" }, "replaced")); await sync(); } catch (er) { toast(er.message, "err"); } } }, "Replace")) : errorCard(e));
      }
    }
    file.value = "";
    try { await sync(); } catch (e) { toast(e.message, "err"); }
  });
  await draw();
}
