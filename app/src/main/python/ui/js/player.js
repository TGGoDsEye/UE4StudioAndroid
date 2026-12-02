// player.js - 3D viewer + playback + video record (model / animation dono ke liye).
import { call, url, upload, ApiError } from "./api.js";
import { h, icon, errorCard, seg, toast } from "./ui.js";
import { state, viewerSettings } from "./state.js";
import { Viewer3D } from "./viewer3d.js";

const BITRATE = { low: 2_500_000, medium: 8_000_000, high: 20_000_000 };
const safeName = s => String(s).replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 100);

async function blobUrl(u) {
  const res = await fetch(u);
  const type = res.headers.get("Content-Type") || "";
  if (!res.ok || type.includes("json")) {
    let body = null; try { body = await res.json(); } catch { /* not json */ }
    throw new ApiError((body && body.error) || { code: "failed", message: "HTTP " + res.status }, res.status);
  }
  return URL.createObjectURL(await res.blob());
}

export class Player {
  constructor(host) {
    this.host = host;
    this.stage = h("div", { class: "viewer", id: "viewer" });
    this.overlay = h("div", { class: "overlay", id: "viewer-stats" }, "");
    this.stage.append(this.overlay);
    this.bar = h("div", { id: "playbar", hidden: true });
    this.err = h("div", { id: "player-error" });
    host.append(this.stage, this.bar, this.err);
    this.viewer = new Viewer3D(this.stage, viewerSettings());
    window.__viewer = this.viewer;
    this._onSettings = () => this.viewer.apply(viewerSettings());
    window.addEventListener("settings", this._onSettings);
    this.anim = null; this._blobs = []; this._tick = setInterval(() => this._updateBar(), 120);
  }

  busy(msg) { this.clearBusy(); this._spin = h("div", { class: "spin", id: "viewer-busy" }, msg); this.stage.append(this._spin); }
  clearBusy() { if (this._spin) { this._spin.remove(); this._spin = null; } }
  showError(e) {
    this.err.replaceChildren(errorCard(e instanceof ApiError ? e : { code: e.code || "failed", message: e.message || String(e) },
      e.code === "missing_key" ? [h("a", { class: "btn", href: "#/settings" }, "Developer option kholo")] : []));
  }

  async _load(u, label) {
    this.err.replaceChildren(); this.busy(label); this.viewer.ready = false;
    let burl;
    try {
      burl = await blobUrl(u); this._blobs.push(burl);
      const st = await this.viewer.load(burl);
      this.overlay.textContent = `${st.triangles.toLocaleString()} tris · ${st.bones} bones` + (st.clips.length ? ` · ${st.clips[0].duration.toFixed(2)}s` : "");
      this._buildBar(st);
      return st;
    } catch (e) {
      this.showError(e); throw e;
    } finally { this.clearBusy(); }
  }

  loadModel(mesh, lod = 0) { this.mesh = mesh; this.lod = lod; this.anim = null; return this._load(url("model.glb", { asset: mesh, lod }), "Model load ho raha hai…"); }
  loadAnim(anim, mesh, lod = 0) { this.mesh = mesh; this.lod = lod; this.anim = anim; return this._load(url("anim.glb", { asset: anim, mesh, lod }), "Animation decode ho rahi hai…"); }
  skeleton(points, bones) { this.viewer.showSkeleton(points, bones); this.overlay.textContent = `${bones.length} bones`; }

  _buildBar(st) {
    this.bar.replaceChildren();
    if (!st.clips.length) { this.bar.hidden = true; return; }
    this.bar.hidden = false;
    const v = this.viewer;
    this.btnPlay = h("button", { id: "btn-play", class: "primary icon-btn", "aria-label": "Play/Pause", onclick: () => { v.toggle(); this._updateBar(); } }, icon("pause"));
    this.scrub = h("input", { id: "scrub", class: "scrub", type: "range", min: 0, max: 1000, value: 0,
      oninput: e => { v.pause(); v.seek(v.duration * e.target.value / 1000); this._updateBar(); } });
    this.timeLbl = h("span", { id: "time-lbl", class: "mono muted" }, "0.00 / " + v.duration.toFixed(2) + "s");
    const speed = h("select", { id: "speed", onchange: e => v.setSpeed(Number(e.target.value)) },
      [0.25, 0.5, 1, 1.5, 2, 3].map(x => h("option", { value: x, selected: x === 1 }, x + "x")));
    const loop = h("label", { class: "row small" }, h("input", { id: "loop", type: "checkbox", checked: true, onchange: e => v.setLoop(e.target.checked) }), "Loop");
    this.bar.append(h("div", { class: "playbar" }, this.btnPlay, this.scrub, this.timeLbl, speed, loop));
    // ---- video export
    const ex = state.settings;
    let fps = ex["animation_export.fps"] || 30, quality = ex["animation_export.quality"] || "medium";
    const fpsSel = h("select", { id: "rec-fps", onchange: e => { fps = Number(e.target.value); } }, [10, 15, 24, 30, 60].map(x => h("option", { value: x, selected: x === fps }, x + " fps")));
    const qSeg = seg([["low", "Low"], ["medium", "Medium"], ["high", "High"]], quality, q => { quality = q; }, "rec-quality");
    this.recBtn = h("button", { id: "btn-record", onclick: () => this.record(fps, quality) }, icon("record"), "Video record");
    this.recOut = h("div", { id: "rec-out" });
    this.bar.append(h("div", { class: "card" }, h("div", { class: "row wrap gap" }, h("b", {}, "Video export"), fpsSel, qSeg, this.recBtn), this.recOut));
  }

  _updateBar() {
    const v = this.viewer; if (!this.btnPlay || !v.clip) return;
    this.btnPlay.replaceChildren(icon(v.playing ? "pause" : "play"));
    if (document.activeElement !== this.scrub) this.scrub.value = Math.round(1000 * v.time / (v.duration || 1));
    this.timeLbl.textContent = `${v.time.toFixed(2)} / ${v.duration.toFixed(2)}s`;
  }

  async record(fps, quality) {
    this.recBtn.disabled = true; this.recOut.replaceChildren(h("div", { class: "progress" }, h("i", { id: "rec-progress" })));
    try {
      const blob = await this.viewer.record({ fps, bitrate: BITRATE[quality], onProgress: p => { const el = document.getElementById("rec-progress"); if (el) el.style.width = (p * 100) + "%"; } });
      const name = safeName(`${(this.anim || this.mesh || "clip").split("/").pop()}_${fps}fps_${quality}`) + ".webm";
      const u = URL.createObjectURL(blob); this._blobs.push(u);
      this.recOut.replaceChildren(h("video", { id: "rec-video", controls: true, src: u, style: "max-width:100%;margin-top:8px", muted: true }),
        h("div", { class: "row wrap gap", style: "margin-top:6px" }, h("a", { class: "btn", id: "rec-dl", href: u, download: name }, icon("download"), "Download " + name),
          h("span", { class: "muted small", id: "rec-size" }, (blob.size / 1024).toFixed(0) + " KB")));
      try {
        const r = await upload("video", blob, name, null, true);
        toast("Video OUTPUT me save hui: " + r.saved, "ok", 5000);
        this.recOut.append(h("div", { class: "muted small mono", id: "rec-saved" }, r.saved));
      } catch (e) { toast("Video server pe save nahi hui: " + e.message, "warn"); }
    } catch (e) { this.recOut.replaceChildren(errorCard({ code: "failed", message: e.message })); }
    finally { this.recBtn.disabled = false; }
  }

  dispose() {
    clearInterval(this._tick); window.removeEventListener("settings", this._onSettings);
    this.viewer.dispose(); this._blobs.forEach(u => URL.revokeObjectURL(u));
    if (window.__viewer === this.viewer) window.__viewer = null;
  }
}
