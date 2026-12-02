// asset.js - ek asset ka viewer: texture / model / animation / skeleton / audio / props / file.
import { call, job, url, ApiError } from "../api.js";
import { h, icon, errorCard, fmtBytes, toast, seg } from "../ui.js";
import { state, baseName } from "../state.js";
import { Player } from "../player.js";

const enc = s => encodeURIComponent(s);
const TEXT_EXT = [".ini", ".txt", ".json", ".lua", ".xml", ".csv"];

function kindOf(i) {
  if (i.cls === "Texture2D") return "texture";
  if (i.cls === "SkeletalMesh" || i.cls === "StaticMesh") return "model";
  if (i.cls === "AnimSequence") return "anim";
  if (i.cls === "Skeleton") return "skeleton";
  if (i.category === "Audio" || [".bnk", ".wem"].includes(i.ext)) return "audio";
  return i.cls ? "props" : "file";
}
const kv = obj => h("dl", { class: "kv" }, Object.entries(obj).filter(([, v]) => v !== null && v !== undefined && v !== "").flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v.nodeType ? v : String(v))]));
const busy = msg => h("div", { class: "card muted", id: "busy" }, msg);
const dl = (href, name, label, id) => h("a", { class: "btn", href, download: name, id }, icon("download"), label);

export async function render(root, id, ctx) {
  const back = h("button", { class: "icon-btn", id: "btn-back", "aria-label": "Back", onclick: () => (history.length > 1 ? history.back() : (location.hash = "#/")) }, icon("back"));
  const title = h("h1", { class: "grow", id: "asset-title" }, baseName(id));
  const badge = h("span", { class: "badge", id: "asset-class" }, "…");
  root.append(h("div", { class: "topbar" }, back, title, badge));
  const body = h("div", { id: "asset-body" }); root.append(body);
  let info;
  try { info = await call("pak.class_of", { asset: id }); } catch (e) { body.append(errorCard(e)); return; }
  if (ctx.dead) return;
  title.textContent = info.path ? baseName(info.path).replace(/\.[^.]+$/, "") : baseName(info.asset || id); badge.textContent = info.cls || info.category || info.ext || "file";
  const kind = kindOf(info); body.dataset.kind = kind;
  try {
    await ({ texture: textureView, model: modelView, anim: animView, skeleton: skeletonView, audio: audioView, props: propsView, file: fileView }[kind])(body, info, ctx);
  } catch (e) { if (!ctx.dead) body.append(errorCard(e)); }
  if (!ctx.dead) body.append(infoCard(info));
}

// ------------------------------------------------------------------ common: info + dependencies
function infoCard(info) {
  const files = h("div", { id: "files-list" });
  const dep = h("div", { id: "dep-out" });
  const card = h("details", { class: "card", id: "info-card", open: true }, h("summary", {}, icon("info"), "File information"),
    kv({ Class: info.cls || info.category, Asset: info.asset, Path: info.path, PAK: info.pak, Skeleton: info.skeleton }), files, dep);
  if ((info.asset || "").startsWith("/") && info.pak !== "UNPACKED") {                     // loose (UNPACKED) package index me nahi hota
    call("pak.package", { pkg: info.asset }).then(d => {
      files.append(h("table", {}, h("tr", {}, h("th", {}, "File"), h("th", {}, "Size"), h("th", {}, "PAK")),
        d.files.map(f => h("tr", {}, h("td", { class: "mono" }, f.path.split("/").pop()), h("td", {}, fmtBytes(f.size)), h("td", {}, f.pak)))));
      if (d.mixed) files.append(h("p", { class: "muted small" }, "Note: kuch companion files alag PAK se aayi hain."));
      const btn = h("button", { id: "btn-deps", onclick: async () => {
        btn.disabled = true; dep.replaceChildren(busy("Dependencies dhundh raha hu…"));
        try {
          const r = await job("pak.resolve", { asset: info.asset, depth: 1 });
          dep.replaceChildren(h("p", {}, h("b", {}, "Found: "), String(r.deps.length), "  ", h("b", {}, "Missing: "), String(r.missing.length)),
            r.deps.length ? h("details", {}, h("summary", {}, "Found packages"), h("ul", {}, r.deps.map(x => h("li", { class: "mono" }, `${x.pkg}  (${x.pak})`)))) : null,
            r.missing.length ? h("details", { open: true }, h("summary", {}, "Missing (kisi PAK me nahi mile)"), h("ul", { id: "missing-list" }, r.missing.map(x => h("li", { class: "mono" }, x)))) : null,
            r.problems.length ? errorCard({ code: "failed", message: r.problems.map(p => `${p.status}: ${p.path || p.pkg}`).join("; ") }) : null);
        } catch (e) { dep.replaceChildren(errorCard(e)); } finally { btn.disabled = false; }
      } }, "Dependencies check");
      files.append(h("div", { style: "margin-top:8px" }, btn));
    }).catch(() => {});
  }
  return card;
}

// ------------------------------------------------------------------ texture
async function textureView(body, info, ctx) {
  const t = await call("texture.info", { asset: info.asset }); if (ctx.dead) return;
  let quality = state.settings.texture_quality || "highest", normal = "auto";
  const img = h("img", { id: "tex-img", alt: t.name });
  const lbl = h("span", { class: "muted small", id: "tex-size" });
  const dlink = h("a", { class: "btn", id: "tex-dl" }, icon("download"), "Download PNG");
  const err = h("div", { id: "tex-err" });
  const refresh = () => {
    const p = { asset: info.asset, quality, normal };
    img.src = url("texture.png", p); dlink.href = url("texture.png", p); dlink.download = `${t.name}_${quality}.png`;
    const i = t.mip_for[quality], m = t.mips[i]; lbl.textContent = m ? `mip ${i} · ${m[0]}×${m[1]}` : "";
  };
  img.onerror = async () => { try { const r = await fetch(img.src); const j = await r.json(); err.replaceChildren(errorCard(j.error)); } catch { err.replaceChildren(errorCard({ code: "failed", message: "image load nahi hui" })); } };
  img.onload = () => err.replaceChildren();
  const save = h("button", { id: "btn-save", onclick: async () => {
    try { const r = await call("texture.export", { asset: info.asset, quality, normal }); toast("Saved: " + r.saved, "ok", 5000); } catch (e) { toast(e.message, "err"); }
  } }, icon("save"), "Save to OUTPUT");
  body.append(h("div", { class: "card" }, h("div", { class: "row wrap gap between" },
    h("div", { class: "row gap wrap" }, seg([["highest", "Highest"], ["medium", "Medium"], ["low", "Low"]], quality, q => { quality = q; refresh(); }, "quality"), lbl),
    h("div", { class: "row gap wrap" }, h("label", { class: "row small" }, "Normal map",
      h("select", { id: "tex-normal", onchange: e => { normal = e.target.value; refresh(); } }, ["auto", "yes", "no"].map(x => h("option", { value: x }, x)))), save, dlink))),
  h("div", { class: "imgbox" }, img), err,
  h("div", { class: "card" }, h("h2", {}, "Texture"), kv({ Format: t.format, Size: `${t.w}×${t.h}`, "Auto normal": t.auto_normal ? "yes" : "no" }),
    h("table", { id: "mip-table" }, h("tr", {}, h("th", {}, "Mip"), h("th", {}, "Size"), h("th", {}, "Data")),
      t.mips.map((m, i) => h("tr", {}, h("td", {}, i), h("td", {}, `${m[0]}×${m[1]}`), h("td", {}, m[2] ? h("span", { class: "badge ok" }, "yes") : h("span", { class: "badge bad" }, "no")))))));
  refresh();
}

// ------------------------------------------------------------------ model (+ animations of its skeleton)
async function modelView(body, info, ctx) {
  const wait = busy("Mesh aur dependencies unpack ho rahi hain…"); body.append(wait);
  let res;
  try { res = await call("model.info", { asset: info.asset }, true); } catch (e) { wait.remove(); throw e; }
  wait.remove(); if (ctx.dead) return;
  const m = res.data; let lod = 0;
  const host = h("div", { id: "player-host" }); body.append(host);
  const player = new Player(host); ctx.onCleanup(() => player.dispose());
  const lodBox = h("div", { class: "row small" });
  const dlGlb = dl("#", `${m.name}.glb`, "Download GLB", "btn-glb-dl");
  const reloadModel = async () => { dlGlb.href = url("model.glb", { asset: info.asset, lod }); try { await player.loadModel(info.asset, lod); } catch { /* error card dikh chuka */ } };
  if (m.lods.length > 1) lodBox.append("LOD", h("select", { id: "lod", onchange: e => { lod = Number(e.target.value); reloadModel(); } }, m.lods.map((l, i) => h("option", { value: i }, `${i} (${l.tris} tris)`))));
  const save = h("button", { id: "btn-save", onclick: async () => {
    try { const r = await call("model.export", { asset: info.asset, lod }); toast("Saved: " + r.saved, "ok", 5000); } catch (e) { toast(e.message, "err"); }
  } }, icon("save"), "Save GLB to OUTPUT");
  body.append(h("div", { class: "card" }, h("div", { class: "row wrap gap between" }, h("div", { class: "row gap wrap" }, h("b", {}, m.kind), lodBox), h("div", { class: "row gap wrap" }, save, dlGlb))));
  if (res.warnings.length) body.append(h("div", { class: "card warn", id: "model-warnings" }, h("b", {}, "Warnings"), h("ul", {}, res.warnings.map(w => h("li", { class: "mono" }, w)))));
  await reloadModel();
  // materials
  body.append(h("details", { class: "card", id: "materials", open: true }, h("summary", {}, icon("cube"), `Materials (${m.materials.length})`),
    m.missing.length ? h("p", { class: "muted small", id: "missing-note" }, "Missing: " + m.missing.join(", ")) : null,
    h("table", {}, h("tr", {}, h("th", {}, "Slot"), h("th", {}, "Material"), h("th", {}, "Textures")),
      m.materials.map(x => h("tr", {}, h("td", {}, x.slot), h("td", {}, x.material), h("td", {}, x.textures.length ? x.textures.map(t =>
        t.found && t.asset ? h("a", { class: "badge ok", href: "#/asset/" + enc(t.asset), style: "margin:2px" }, t.name) : h("span", { class: "badge bad", style: "margin:2px" }, t.name + " (missing)")) : "-"))))));
  if (m.kind === "SkeletalMesh" && (m.skeleton_asset || m.skeleton)) await animationsSection(body, info, m, player, () => lod, ctx);
}

async function animationsSection(body, info, m, player, getLod, ctx) {
  const list = h("div", { class: "list", id: "anim-list" });
  const filter = h("input", { id: "anim-filter", placeholder: "Animation filter…", oninput: () => draw() });
  let items = [], pending = 0, selected = null;
  const card = h("div", { class: "card", id: "anims-card" }, h("div", { class: "row between wrap" }, h("h2", {}, icon("film"), " Animations"), filter), list);
  body.append(card);
  const draw = () => {
    const q = filter.value.toLowerCase(); list.replaceChildren();
    const shown = items.filter(a => a.pkg.toLowerCase().includes(q));
    if (!items.length) {
      list.append(h("p", { class: "muted", id: "anim-empty" }, pending ? `Is skeleton ki animations abhi index me nahi (classification baaki: ${pending}).` : "Is skeleton ki koi animation PAK index me nahi mili."),
        pending ? h("button", { id: "btn-classify-here", onclick: async e => { e.target.disabled = true; try { await job("pak.classify", { seconds: 120 }); await load(); } catch (er) { toast(er.message, "err"); } } }, "Classify karo") : null);
    }
    shown.forEach(a => list.append(h("button", { class: "item" + (a.pkg === selected ? " on" : ""), dataset: { pkg: a.pkg }, onclick: async () => {
      selected = a.pkg; draw();
      try { await player.loadAnim(a.pkg, info.asset, getLod()); } catch { /* player error card dikha raha hai */ }
    } }, icon("film"), h("div", { class: "grow" }, h("div", { class: "t" }, a.name), h("div", { class: "s" }, a.pak + " · " + fmtBytes(a.size))))));
  };
  const load = async () => {
    const d = await call("anim.for_skeleton", { skeleton: m.skeleton_asset || m.skeleton, limit: 500 });
    if (ctx.dead) return; items = d.animations; pending = d.unclassified; draw();
  };
  await load();
}

// ------------------------------------------------------------------ animation (mesh chun ke chalao)
async function animView(body, info, ctx) {
  const a = await call("anim.info", { asset: info.asset }); if (ctx.dead) return;
  body.append(h("div", { class: "card" }, h("h2", {}, "Animation"), kv({ Name: a.name, Frames: a.frames, Length: a.length ? a.length.toFixed(2) + " s" : null, Skeleton: a.skeleton,
    "Skeleton asset": a.skeleton_asset, "Skeleton PAK me": a.skeleton_available ? h("span", { class: "badge ok" }, "haan") : h("span", { class: "badge bad", id: "skel-missing" }, "nahi (animation play nahi hogi)") })));
  const host = h("div", { id: "player-host", hidden: true }); const listCard = h("div", { class: "card", id: "mesh-card" }, h("h2", {}, icon("cube"), " Mesh chuno"));
  const list = h("div", { class: "list", id: "mesh-list" }); listCard.append(list); body.append(listCard, host);
  let player = null;
  const d = await call("anim.for_skeleton", { skeleton: a.skeleton_asset || a.skeleton || "", limit: 500 }).catch(() => ({ meshes: [], unclassified: 0 }));
  if (ctx.dead) return;
  if (!d.meshes.length) list.append(h("p", { class: "muted", id: "mesh-empty" }, "Is skeleton ka koi SkeletalMesh index me nahi mila."));
  d.meshes.forEach(me => list.append(h("button", { class: "item", dataset: { pkg: me.pkg }, onclick: async () => {
    host.hidden = false; if (!player) { player = new Player(host); ctx.onCleanup(() => player.dispose()); }
    try { await player.loadAnim(info.asset, me.pkg, 0); } catch { /* error card dikh gaya */ }
  } }, icon("cube"), h("div", { class: "grow" }, h("div", { class: "t" }, me.name), h("div", { class: "s" }, me.pak)))));
}

// ------------------------------------------------------------------ skeleton
async function skeletonView(body, info, ctx) {
  const wait = busy("Skeleton padh raha hu…"); body.append(wait);
  const s = await call("anim.skeleton", { asset: info.asset }); wait.remove(); if (ctx.dead) return;
  const host = h("div", { id: "player-host" }); body.append(host);
  const player = new Player(host); ctx.onCleanup(() => player.dispose()); player.skeleton(s.points, s.bones);
  const json = URL.createObjectURL(new Blob([JSON.stringify(s, null, 1)], { type: "application/json" })); ctx.onCleanup(() => URL.revokeObjectURL(json));
  body.append(h("div", { class: "card" }, h("div", { class: "row between wrap" }, h("h2", {}, icon("bone"), `Skeleton ${s.name}`), dl(json, `${s.name}.skeleton.json`, "Download JSON", "btn-skel-json")),
    kv({ Bones: s.bones.length, Sockets: s.sockets.length, "Slot groups": s.slot_groups.length, Issues: s.issues.length || "none" })),
  h("details", { class: "card", id: "bones" }, h("summary", {}, "Bones"), h("table", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "Name"), h("th", {}, "Parent"), h("th", {}, "Retarget")),
    s.bones.map((b, i) => h("tr", {}, h("td", {}, i), h("td", {}, b[0]), h("td", {}, b[1]), h("td", {}, b[2]))))),
  s.sockets.length ? h("details", { class: "card", id: "sockets" }, h("summary", {}, `Sockets (${s.sockets.length})`), h("table", {}, h("tr", {}, h("th", {}, "Socket"), h("th", {}, "Bone")),
    s.sockets.map(k => h("tr", {}, h("td", {}, k.name), h("td", {}, k.bone))))) : null);
}

// ------------------------------------------------------------------ audio (.bnk/.wem)
async function audioView(body, info, ctx) {
  const path = info.path || info.asset;
  const a = await call("audio.info", { path }); if (ctx.dead) return;
  body.append(h("div", { class: "card" }, h("h2", {}, icon("wave"), ` ${a.kind.toUpperCase()} · ${a.items.length} audio`),
    a.decoder ? null : h("p", { class: "badge warn", id: "decoder-missing" }, "wem2ogg install nahi hai - play/convert nahi hoga (pip install wem2ogg)")));
  a.items.forEach(it => {
    const params = { path, n: it.n === "" ? undefined : it.n };
    const audio = h("audio", { controls: true, preload: "none", class: "grow", dataset: { n: String(it.n) } });
    if (a.decoder) audio.src = url("audio.ogg", params);
    body.append(h("div", { class: "card audio-item" }, h("div", { class: "row between wrap" }, h("b", {}, "wem " + (it.n === "" ? "" : it.n)),
      h("span", { class: "muted small" }, [it.codec, it.ch ? it.ch + "ch" : null, it.rate ? it.rate + " Hz" : null, it.dur ? it.dur + " s" : null, fmtBytes(it.size)].filter(Boolean).join(" · "))),
    a.decoder ? h("div", { class: "row wrap gap", style: "margin-top:6px" }, audio,
      h("button", { class: "save-audio", onclick: async () => { try { const r = await call("audio.export", params); toast("Saved: " + r.saved, "ok", 5000); } catch (e) { toast(e.message, "err"); } } }, icon("save"), "Save .ogg"),
      dl(url("audio.ogg", params), `${baseName(path)}_${it.n}.ogg`, "Download")) : null));
  });
}

// ------------------------------------------------------------------ props / generic file
async function propsView(body, info, ctx) {
  const wait = busy("Properties padh raha hu…"); body.append(wait);
  let d; try { d = await call("props.dump", { asset: info.asset }); } catch (e) { wait.remove(); throw e; }
  wait.remove(); if (ctx.dead) return;
  const txt = JSON.stringify(d, null, 1); const big = txt.length > 80000;
  const u = URL.createObjectURL(new Blob([txt], { type: "application/json" })); ctx.onCleanup(() => URL.revokeObjectURL(u));
  body.append(h("div", { class: "card" }, h("div", { class: "row between wrap" }, h("h2", {}, icon("doc"), ` ${info.cls} · properties`), dl(u, `${baseName(info.asset)}.props.json`, "Download JSON", "btn-props-json")),
    h("p", { class: "muted small" }, `${d.exports.length} exports`), h("pre", { id: "props-json" }, big ? txt.slice(0, 80000) + "\n… (truncated, poora Download JSON me)" : txt)));
}

async function fileView(body, info, ctx) {
  const path = info.path || info.asset; const ext = (info.ext || "").toLowerCase(), u = url("pak.read", { path });
  const res = await fetch(u);                                   // pak.read binary file result hai (JSON nahi)
  if (!res.ok) { let b = null; try { b = await res.json(); } catch { /* not json */ } throw new ApiError((b && b.error) || { code: "failed", message: "HTTP " + res.status }, res.status); }
  const blob = await res.blob(); if (ctx.dead) return;
  const name = baseName(path), box = h("div", { id: "file-preview" });
  body.append(h("div", { class: "card" }, h("div", { class: "row between wrap" }, h("h2", {}, icon("doc"), " File"), dl(u, name, "Download", "btn-file-dl")),
    kv({ Name: name, Size: fmtBytes(blob.size), Type: res.headers.get("Content-Type") })), box);
  if (TEXT_EXT.includes(ext) && blob.size < 400000) box.append(h("pre", { id: "file-text" }, (await blob.text()).slice(0, 60000)));
}
