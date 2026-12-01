// player.js - UModel-style viewer toolbar and playback.
import { url, upload, ApiError } from "./api.js";
import { h, icon, errorCard, seg, toast } from "./ui.js";
import { state, viewerSettings } from "./state.js";
import { Viewer3D } from "./viewer3d.js";

const BITRATE = { low: 2_500_000, medium: 8_000_000, high: 20_000_000 };

async function blobUrl(address) {
  const res = await fetch(address);
  const type = res.headers.get("Content-Type") || "";
  if (!res.ok || type.includes("json")) {
    let body = null;
    try { body = await res.json(); } catch { /* not json */ }
    throw new ApiError((body && body.error) || { code: "failed", message: "HTTP " + res.status }, res.status);
  }
  return URL.createObjectURL(await res.blob());
}

export class Player {
  constructor(host) {
    this.host = host;
    this.stage = h("div", { class: "viewer", id: "viewer" });
    this.overlay = h("div", { class: "overlay", id: "viewer-stats" }, "");
    this.toolbar = h("div", { class: "viewer-toolbar", id: "viewer-toolbar" });
    this.stage.append(this.overlay, this.toolbar);
    this.bar = h("div", { id: "playbar", hidden: true });
    this.err = h("div", { id: "player-error" });
    host.append(this.stage, this.bar, this.err);

    this.viewer = new Viewer3D(this.stage, viewerSettings());
    window.__viewer = this.viewer;
    this._onSettings = () => this.viewer.apply(viewerSettings());
    window.addEventListener("settings", this._onSettings);
    this.anim = null;
    this._blobs = [];
    this._tick = setInterval(() => this._updateBar(), 120);
  }

  buildToolbar() {
    const reset = h("button", { class: "icon-btn", id: "viewer-reset", type: "button", "aria-label": "Reset camera", onclick: () => this.viewer.resetCamera() }, icon("refresh"));
    const grid = h("button", { class: "icon-btn viewer-tool-on", id: "viewer-grid", type: "button", "aria-label": "Toggle grid", onclick: event => {
      const visible = event.currentTarget.dataset.visible !== "true";
      event.currentTarget.dataset.visible = String(visible);
      event.currentTarget.classList.toggle("viewer-tool-on", visible);
      this.viewer.setGridVisible(visible);
    } }, icon("cube"));
    grid.dataset.visible = "true";

    const wire = h("button", { class: "icon-btn", id: "viewer-wireframe", type: "button", "aria-label": "Toggle wireframe", onclick: event => {
      const enabled = event.currentTarget.dataset.enabled !== "true";
      event.currentTarget.dataset.enabled = String(enabled);
      event.currentTarget.classList.toggle("viewer-tool-on", enabled);
      this.viewer.setWireframe(enabled);
    } }, icon("film"));

    const fov = h("input", { id: "viewer-fov", class: "viewer-fov", type: "range", min: 20, max: 90, value: 45,
      "aria-label": "Camera field of view", oninput: event => this.viewer.setFov(Number(event.target.value)) });

    this.toolbar.replaceChildren(reset, grid, wire, h("span", { class: "viewer-fov-label" }, "FOV"), fov);
  }

  busy(message) {
    this.clearBusy();
    this._spin = h("div", { class: "spin", id: "viewer-busy" }, message);
    this.stage.append(this._spin);
  }
  clearBusy() { if (this._spin) { this._spin.remove(); this._spin = null; } }

  showError(error) {
    this.err.replaceChildren(errorCard(error instanceof ApiError ? error : {
      code: error.code || "failed", message: error.message || String(error)
    }, error.code === "missing_key" ? [h("a", { class: "btn", href: "#/settings" }, "Developer option kholo")] : []));
  }

  async _load(address, label) {
    this.err.replaceChildren();
    this.busy(label);
    this.viewer.ready = false;
    let blobAddress;
    try {
      blobAddress = await blobUrl(address);
      this._blobs.push(blobAddress);
      const stats = await this.viewer.load(blobAddress);
      this.buildToolbar();
      this.overlay.textContent = `${stats.triangles.toLocaleString()} tris · ${stats.meshes} meshes · ${stats.bones} bones`;
      this._buildBar(stats);
      return stats;
    } catch (error) {
      this.showError(error);
      throw error;
    } finally {
      this.clearBusy();
    }
  }

  loadModel(mesh, lod = 0) {
    this.mesh = mesh;
    this.lod = lod;
    this.anim = null;
    return this._load(url("model.glb", { asset: mesh, lod }), "Model aur textures load ho rahe hain…");
  }

  loadAnim(anim, mesh, lod = 0) {
    this.mesh = mesh;
    this.lod = lod;
    this.anim = anim;
    return this._load(url("anim.glb", { asset: anim, mesh, lod }), "Animation decode ho rahi hai…");
  }

  skeleton(points, bones) {
    this.viewer.showSkeleton(points, bones);
    this.buildToolbar();
    this.overlay.textContent = `${bones.length} bones · skeleton view`;
  }

  _buildBar(stats) {
    this.bar.replaceChildren();
    if (!stats.clips.length) { this.bar.hidden = true; return; }
    this.bar.hidden = false;

    const viewer = this.viewer;
    this.btnPlay = h("button", { id: "btn-play", class: "primary icon-btn", "aria-label": "Play/Pause", onclick: () => { viewer.toggle(); this._updateBar(); } }, icon("pause"));
    this.scrub = h("input", { id: "scrub", class: "scrub", type: "range", min: 0, max: 1000, value: 0,
      oninput: event => { viewer.pause(); viewer.seek(viewer.duration * event.target.value / 1000); this._updateBar(); } });
    this.timeLbl = h("span", { id: "time-lbl", class: "mono muted" }, "0.00 / " + viewer.duration.toFixed(2) + "s");

    const speed = h("select", { id: "speed", onchange: event => viewer.setSpeed(Number(event.target.value)) },
      [0.25, 0.5, 1, 1.5, 2, 3].map(value => h("option", { value, selected: value === 1 }, value + "x")));
    const loop = h("label", { class: "row small" },
      h("input", { id: "loop", type: "checkbox", checked: true, onchange: event => viewer.setLoop(event.target.checked) }), "Loop");

    this.bar.append(h("div", { class: "playbar" }, this.btnPlay, this.scrub, this.timeLbl, speed, loop));

    const settings = state.settings;
    let fps = settings["animation_export.fps"] || 30;
    let quality = settings["animation_export.quality"] || "medium";
    const fpsSelect = h("select", { id: "rec-fps", onchange: event => { fps = Number(event.target.value); } },
      [10, 15, 24, 30, 60].map(value => h("option", { value, selected: value === fps }, value + " fps")));
    const qualitySegment = seg([["low", "Low"], ["medium", "Medium"], ["high", "High"]], quality,
      value => { quality = value; }, "rec-quality");
    this.recBtn = h("button", { id: "btn-record", onclick: () => this.record(fps, quality) }, icon("record"), "Video record");
    this.recOut = h("div", { id: "rec-out" });
    this.bar.append(h("div", { class: "card" },
      h("div", { class: "row wrap gap" }, h("b", {}, "Video export"), fpsSelect, qualitySegment, this.recBtn), this.recOut));
  }

  _updateBar() {
    const viewer = this.viewer;
    if (!this.btnPlay || !viewer.clip) return;
    this.btnPlay.replaceChildren(icon(viewer.playing ? "pause" : "play"));
    if (document.activeElement !== this.scrub) {
      this.scrub.value = Math.round(1000 * viewer.time / (viewer.duration || 1));
    }
    this.timeLbl.textContent = `${viewer.time.toFixed(2)} / ${viewer.duration.toFixed(2)}s`;
  }

  async record(fps, quality) {
    this.recBtn.disabled = true;
    this.recOut.replaceChildren(h("div", { class: "progress" }, h("i", { id: "rec-progress" })));
    try {
      const blob = await this.viewer.record({
        fps,
        bitrate: BITRATE[quality],
        onProgress: progress => {
          const bar = document.getElementById("rec-progress");
          if (bar) bar.style.width = `${progress * 100}%`;
        }
      });
      const safeName = String((this.anim || this.mesh || "clip").split("/").pop())
        .replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 100);
      const name = `${safeName}_${fps}fps_${quality}.webm`;
      const objectUrl = URL.createObjectURL(blob);
      this._blobs.push(objectUrl);
      this.recOut.replaceChildren(
        h("video", { id: "rec-video", controls: true, src: objectUrl, style: "max-width:100%;margin-top:8px", muted: true }),
        h("div", { class: "row wrap gap", style: "margin-top:6px" },
          h("a", { class: "btn", id: "rec-dl", href: objectUrl, download: name }, icon("download"), "Download " + name),
          h("span", { class: "muted small", id: "rec-size" }, (blob.size / 1024).toFixed(0) + " KB")));
      try {
        const result = await upload("video", blob, name, null, true);
        toast("Video OUTPUT me save hui: " + result.saved, "ok", 5000);
      } catch (error) {
        toast("Video server pe save nahi hui: " + error.message, "warn");
      }
    } catch (error) {
      this.recOut.replaceChildren(errorCard({ code: "failed", message: error.message }));
    } finally {
      this.recBtn.disabled = false;
    }
  }

  dispose() {
    clearInterval(this._tick);
    window.removeEventListener("settings", this._onSettings);
    this.viewer.dispose();
    this._blobs.forEach(address => URL.revokeObjectURL(address));
    if (window.__viewer === this.viewer) window.__viewer = null;
  }
}
