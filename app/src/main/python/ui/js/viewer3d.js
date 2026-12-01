// viewer3d.js - three.js viewer: model (GLB), animation, skeleton, video record.
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const SENS = { slow: 0.4, normal: 1.0, fast: 2.2 };
const RES_H = { "480p": 480, "720p": 720, "1080p": 1080 };

export class Viewer3D {
  constructor(container, settings = {}) {
    this.container = container;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.canvas = this.renderer.domElement;
    container.append(this.canvas);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(45, 1, 0.01, 5000);
    this.camera.position.set(2, 1.4, 3);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x444455, 1.1));
    const d = new THREE.DirectionalLight(0xffffff, 1.6); d.position.set(3, 6, 4); this.scene.add(d);
    const d2 = new THREE.DirectionalLight(0xffffff, 0.6); d2.position.set(-4, 2, -3); this.scene.add(d2);
    this.controls = new OrbitControls(this.camera, this.canvas);
    this.controls.enableDamping = true;
    this.root = new THREE.Group(); this.scene.add(this.root);
    this.mixer = null; this.action = null; this.clip = null;
    this.speed = 1; this.playing = false; this.loop = true;
    this.fps = 60; this._last = 0; this._raf = 0; this._dead = false; this._frames = 0;
    this.stats = { triangles: 0, meshes: 0, bones: 0, clips: [] };
    this.ready = false;
    this.settings = { background: "#1a1a1a", sensitivity: "normal", resolution: "auto", fps: 60, ...settings };
    this.apply(this.settings);
    this._ro = new ResizeObserver(() => this.resize()); this._ro.observe(container);
    this.resize();
    this._loop = this._loop.bind(this);
    this._raf = requestAnimationFrame(this._loop);
  }

  apply(s) {
    this.settings = { ...this.settings, ...s };
    const { background, sensitivity, resolution, fps } = this.settings;
    this.scene.background = new THREE.Color(background);
    this.container.style.background = background;
    this.controls.rotateSpeed = SENS[sensitivity] ?? 1;
    this.controls.zoomSpeed = SENS[sensitivity] ?? 1;
    this.controls.panSpeed = SENS[sensitivity] ?? 1;
    this.fps = Math.max(5, Math.min(120, Number(fps) || 60));
    this.resolution = resolution;
    this.resize();
  }

  resize() {
    const w = Math.max(1, this.container.clientWidth), h = Math.max(1, this.container.clientHeight);
    let ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (RES_H[this.resolution]) ratio = Math.max(0.25, Math.min(3, RES_H[this.resolution] / h));
    this.renderer.setPixelRatio(ratio);
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
    this.pixelRatio = ratio;
  }

  clear() {
    this.root.traverse(o => {
      if (o.geometry) o.geometry.dispose();
      if (o.material) (Array.isArray(o.material) ? o.material : [o.material]).forEach(m => { for (const v of Object.values(m)) if (v && v.isTexture) v.dispose(); m.dispose(); });
    });
    this.root.clear();
    if (this.mixer) { this.mixer.stopAllAction(); this.mixer = null; }
    this.action = null; this.clip = null; this.playing = false; this.ready = false;
  }

  async load(url) {
    this.ready = false;
    const gltf = await new GLTFLoader().loadAsync(url);
    this.clear();
    this.root.add(gltf.scene);
    let tris = 0, meshes = 0, bones = 0;
    gltf.scene.traverse(o => {
      if (o.isMesh || o.isSkinnedMesh) { meshes++; const g = o.geometry; tris += (g.index ? g.index.count : g.attributes.position.count) / 3; o.frustumCulled = false; }
      if (o.isBone) bones++;
    });
    this.stats = { triangles: Math.round(tris), meshes, bones, clips: gltf.animations.map(a => ({ name: a.name, duration: a.duration })) };
    if (gltf.animations.length) {
      this.mixer = new THREE.AnimationMixer(gltf.scene);
      this.clip = gltf.animations[0];
      this.action = this.mixer.clipAction(this.clip);
      this.action.setLoop(this.loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
      this.action.clampWhenFinished = true;
      this.action.play();
      this.playing = true;
      this.fitAnimated();
    } else this.fit();
    this.ready = true;
    return this.stats;
  }

  fit() { this._frame(new THREE.Box3().setFromObject(this.root, true)); }

  _frame(box) {
    if (box.isEmpty()) return;
    const size = box.getSize(new THREE.Vector3()), c = box.getCenter(new THREE.Vector3());
    const r = Math.max(size.x, size.y, size.z) || 1;
    this.camera.near = r / 1000; this.camera.far = r * 100; this.camera.updateProjectionMatrix();
    this.camera.position.copy(c).add(new THREE.Vector3(r * 0.9, r * 0.55, r * 1.5));
    this.controls.target.copy(c); this.controls.update();
    this.size = r;
  }

  /** Animation ke saare frames sample karke camera aisa lagao ki model poori animation me frame ke andar rahe. */
  fitAnimated() {
    if (!this.action) return this.fit();
    const box = new THREE.Box3(), tmp = new THREE.Box3(), dur = this.clip.duration, n = 16;
    for (let i = 0; i <= n; i++) {
      this.action.time = dur * i / n; this.mixer.update(0); this.root.updateMatrixWorld(true);
      tmp.setFromObject(this.root, true); if (!tmp.isEmpty()) box.union(tmp);
    }
    this.action.time = 0; this.mixer.update(0); this.root.updateMatrixWorld(true);
    this._frame(box);
  }

  /** skeleton: points = [[x,y,z]...] (GL space), bones = [[name, parent, mode]...] */
  showSkeleton(points, bones) {
    this.clear();
    const pos = [];
    bones.forEach(([_n, p], i) => { if (p >= 0 && points[p]) pos.push(...points[p], ...points[i]); });
    const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    const lines = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0x4c8dff }));
    this.root.add(lines);
    const pg = new THREE.BufferGeometry(); pg.setAttribute("position", new THREE.Float32BufferAttribute(points.flat(), 3));
    this.root.add(new THREE.Points(pg, new THREE.PointsMaterial({ color: 0xffb020, size: 4, sizeAttenuation: false })));
    this.stats = { triangles: 0, meshes: 0, bones: bones.length, clips: [] };
    this.fit(); this.ready = true;
  }

  // ---------------- playback
  get duration() { return this.clip ? this.clip.duration : 0; }
  get time() { return this.action ? this.action.time % (this.clip.duration || 1) : 0; }
  play() { if (this.action) { this.action.paused = false; this.playing = true; } }
  pause() { if (this.action) { this.action.paused = true; this.playing = false; } }
  toggle() { this.playing ? this.pause() : this.play(); return this.playing; }
  setSpeed(x) { this.speed = x; }
  setLoop(on) { this.loop = on; if (this.action) this.action.setLoop(on ? THREE.LoopRepeat : THREE.LoopOnce, Infinity); }
  seek(t) { if (this.action) { this.action.time = Math.max(0, Math.min(t, this.duration)); this.mixer.update(0); } }

  _loop(now) {
    if (this._dead) return;
    this._raf = requestAnimationFrame(this._loop);
    const minDt = 1000 / this.fps;
    if (now - this._last < minDt - 1) return;
    const dt = Math.min(0.1, (now - (this._last || now)) / 1000); this._last = now;
    if (this.mixer && this.playing) this.mixer.update(dt * this.speed);
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
    this._frames++;
  }

  /** Ek baar animation chalake video record (webm). -> Blob */
  async record({ fps = 30, bitrate = 8_000_000, onProgress } = {}) {
    if (!this.action) throw new Error("animation load nahi hai");
    if (typeof MediaRecorder === "undefined" || !this.canvas.captureStream) throw new Error("is browser me video record support nahi hai");
    const mime = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"].find(m => MediaRecorder.isTypeSupported(m));
    if (!mime) throw new Error("webm video support nahi hai");
    const prevFps = this.fps, prevSpeed = this.speed, prevLoop = this.loop;
    this.fps = Math.max(this.fps, fps); this.speed = 1; this.setLoop(true);
    this.seek(0); this.play();
    const rec = new MediaRecorder(this.canvas.captureStream(fps), { mimeType: mime, videoBitsPerSecond: bitrate });
    const chunks = []; rec.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
    const done = new Promise(res => { rec.onstop = res; });
    rec.start(250);
    const total = Math.max(0.5, this.duration), t0 = performance.now();
    await new Promise(res => {
      const tick = () => {
        const p = Math.min(1, (performance.now() - t0) / 1000 / total);
        if (onProgress) onProgress(p);
        p >= 1 ? res() : setTimeout(tick, 100);
      };
      tick();
    });
    rec.stop(); await done;
    this.fps = prevFps; this.speed = prevSpeed; this.setLoop(prevLoop);
    return new Blob(chunks, { type: mime.split(";")[0] });
  }

  pixels() {            // test/debug: canvas me background ke alawa kitne pixels hain
    const c = document.createElement("canvas"); c.width = 160; c.height = 120;
    const x = c.getContext("2d"); x.drawImage(this.canvas, 0, 0, 160, 120);
    const d = x.getImageData(0, 0, 160, 120).data, hex = this.settings.background;
    let n = 0; const br = parseInt(hex.slice(1, 3), 16), bgc = parseInt(hex.slice(3, 5), 16), bb = parseInt(hex.slice(5, 7), 16);   // sRGB, jaisa screen pe dikhta hai
    for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - br) + Math.abs(d[i + 1] - bgc) + Math.abs(d[i + 2] - bb) > 24) n++;
    return n;
  }

  dispose() {
    this._dead = true; cancelAnimationFrame(this._raf); this._ro.disconnect();
    this.clear(); this.controls.dispose(); this.renderer.dispose(); this.canvas.remove();
  }
}
