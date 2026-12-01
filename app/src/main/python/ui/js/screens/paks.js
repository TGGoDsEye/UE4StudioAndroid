// Indexed PAK archive browser. Asset rows open the existing dependency-aware viewer.
import { call, job } from "../api.js";
import { h, icon, errorCard, fmtBytes, toast } from "../ui.js";

const enc = value => encodeURIComponent(value);
const backButton = () => h("button", {
  class: "icon-btn", type: "button", "aria-label": "Back",
  onclick: () => { if (history.length > 1) history.back(); else location.hash = "#/"; }
}, icon("back"));

function fileIcon(item) {
  if (item.category === "Models") return "cube";
  if (item.category === "Textures") return "image";
  if (item.category === "Animations") return "film";
  if (item.category === "Skeletons") return "bone";
  if (item.category === "Audio") return "wave";
  return "doc";
}

export async function render(root, pakName, ctx) {
  if (!pakName) return renderPakList(root, ctx);

  const title = h("h1", { class: "grow" }, pakName);
  const search = h("input", { type: "search", placeholder: "Filter files in this PAK…", autocomplete: "off" });
  const detail = h("div", { id: "pak-detail" });
  const items = h("div", { class: "list", id: "pak-files" });
  const controls = h("div", { class: "row gap wrap", style: "margin:12px 0" });
  root.append(h("div", { class: "topbar" }, backButton(), title),
    h("div", { class: "searchbox" }, icon("search"), search), detail, controls, items);

  let offset = 0;
  let total = 0;
  let busy = false;
  let timer = 0;
  let query = "";
  let unclassifiedShown = false;

  const load = async (append = false) => {
    if (busy || ctx.dead) return;
    busy = true;
    if (!append) {
      offset = 0;
      items.replaceChildren(h("p", { class: "muted card", id: "pak-loading" }, "Index se files load ho rahi hain…"));
    }
    try {
      const page = await call("pak.contents", { pak: pakName, q: query, offset, limit: 60 });
      if (ctx.dead) return;
      total = page.total;
      const p = page.pak;
      title.textContent = p.name;
      detail.replaceChildren(
        h("div", { class: "card", id: "pak-summary" },
          h("div", { class: "row between wrap" },
            h("div", {}, h("h2", {}, p.name), h("p", { class: "muted small" }, `${fmtBytes(p.size)} · ${p.nfiles.toLocaleString()} indexed files`)),
            h("span", { class: "badge " + (p.error ? "bad" : "ok") }, p.error ? "Index error" : `${p.variant || "PAK"} · v${p.version ?? "?"}`)),
          p.mount ? h("p", { class: "mono small" }, "Mount: " + p.mount) : null,
          p.error ? h("p", { class: "muted small" }, p.error) : null,
          h("p", { class: "muted small" }, `${total.toLocaleString()} matching entries in the index`))
      );
      if (!append) items.replaceChildren();
      if (!page.items.length && !append) {
        items.append(h("p", { class: "muted card" }, "Is PAK me matching indexed files nahi mili."));
      }
      for (const file of page.items) {
        const primary = [".uasset", ".umap"].includes(file.ext);
        const openAsset = file.pkg || file.path;
        const row = h("button", {
          class: "item", type: "button", dataset: { path: file.path, pkg: file.pkg || "" },
          onclick: () => { location.hash = "#/asset/" + enc(openAsset); }
        },
          icon(fileIcon(file)),
          h("div", { class: "grow" },
            h("div", { class: "t" }, file.path.split("/").pop()),
            h("div", { class: "s" }, file.type + (file.category ? ` · ${file.category}` : "") + ` · ${file.ext || "file"}`),
            h("div", { class: "s mono" }, file.path)),
          h("span", { class: "badge" }, fmtBytes(file.size))
        );
        if (primary && file.cls) row.dataset.cls = file.cls;
        items.append(row);
      }
      offset += page.items.length;
      controls.replaceChildren(
        h("span", { class: "muted small grow" }, `${Math.min(offset, total).toLocaleString()} / ${total.toLocaleString()} entries`),
        offset < total ? h("button", { id: "pak-more", onclick: () => load(true) }, "Load more") : null
      );

      const needsClassification = page.items.some(file => file.ext === ".uasset" || file.ext === ".umap") &&
        page.items.some(file => file.type === "Unclassified asset");
      if (needsClassification && !unclassifiedShown) {
        unclassifiedShown = true;
        controls.prepend(h("button", {
          id: "pak-classify", class: "primary", onclick: async event => {
            event.currentTarget.disabled = true;
            try {
              const result = await job("pak.classify_pak", { pak: pakName, seconds: 60 }, progress => {
                const button = document.getElementById("pak-classify");
                if (button && progress?.total) button.textContent = `Classifying ${progress.done}/${progress.total}…`;
              });
              toast(`Classified ${result.done}; ${result.remaining} remaining` + (result.failed ? ` · ${result.failed} failed` : ""),
                result.remaining || result.failed ? "warn" : "ok", 5000);
              unclassifiedShown = false;
              await load(false);
            } catch (error) {
              toast(error.message || String(error), "err", 5000);
              event.currentTarget.disabled = false;
            }
          }
        }, "Classify this PAK"));
      }
    } catch (error) {
      if (!ctx.dead) {
        detail.replaceChildren(errorCard(error));
        if (!append) items.replaceChildren();
      }
    } finally {
      busy = false;
    }
  };

  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { query = search.value.trim(); unclassifiedShown = false; load(false); }, 220);
  });
  ctx.onCleanup(() => clearTimeout(timer));
  await load(false);
}

async function renderPakList(root, ctx) {
  root.append(h("div", { class: "topbar" }, backButton(), h("h1", { class: "grow" }, "PAK Library"),
    h("a", { class: "btn", href: "#/import" }, icon("upload"), "Import")));
  const summary = h("div", { id: "pak-list-summary" });
  const list = h("div", { class: "list", id: "pak-list" });
  const refresh = h("button", { id: "pak-refresh", onclick: async event => {
    event.currentTarget.disabled = true;
    try {
      const sync = await job("pak.sync", {});
      toast(`Index updated · +${sync.added.length} new · ${sync.updated.length} updated`, "ok");
      await draw();
    } catch (error) { toast(error.message, "err"); }
    finally { event.currentTarget.disabled = false; }
  } }, icon("refresh"), "Refresh index");
  root.append(summary, h("div", { class: "row between wrap" }, h("p", { class: "muted small" }, "PAKs aur unke indexed entries"), refresh), list);

  async function draw() {
    try {
      const data = await call("pak.paks");
      if (ctx.dead) return;
      summary.replaceChildren(h("div", { class: "card" },
        h("h2", {}, `${data.stats.paks} PAK · ${data.stats.files.toLocaleString()} indexed files`),
        h("p", { class: "muted small" }, "PAK select karo to uske indexed files, sizes aur detected asset types dekho.")));
      list.replaceChildren();
      if (!data.paks.length) {
        list.append(h("div", { class: "card muted" }, "Abhi PAK nahi hai. Import se .pak files add karo."));
        return;
      }
      for (const pak of data.paks) {
        list.append(h("button", {
          class: "item", type: "button", dataset: { pak: pak.name },
          onclick: () => { location.hash = "#/pak/" + enc(pak.name); }
        },
          icon("folder"),
          h("div", { class: "grow" }, h("div", { class: "t" }, pak.name),
            h("div", { class: "s" }, `${pak.nfiles.toLocaleString()} files · ${pak.mount || "Mount unknown"}`)),
          h("span", { class: "badge" }, fmtBytes(pak.size)),
          pak.error ? h("span", { class: "badge bad", title: pak.error }, "Error") : null
        ));
      }
    } catch (error) {
      if (!ctx.dead) list.replaceChildren(errorCard(error));
    }
  }
  await draw();
}
