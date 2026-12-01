import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const SENS = { slow: 0.4, normal: 1.0, fast: 2.2 };
const RES_H = { "480p": 480, "720p": 720, "1080p": 1080 };

export class Viewer3D {
  constructor(container, settings = {}) {
    this.container = container;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.canvas = this.renderer.domElement;
    container.append(this.canvas);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(45, 1, 0.01, 5000);
    this.camera.position.set(2, 1.4, 3);

    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x7f849b, 1.35));
    const key = new THREE.DirectionalLight(0xffffff, 1.8); key.position.set(4, 8, 5); this.scene.add(key);
    const fill = new THREE.DirectionalLight(0xb8cfff, 0.7); fill.position.set(-5, 3, -4); this.scene.add(fill);

    this.controls = new OrbitControls(this.camera, this.canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.07;
    this.root = new THREE.Group(); this.scene.add(this.root);

    this.grid = new THREE.GridHelper(100, 100, 0x6e83a7, 0x30384a);
    this.grid.position.y = -0.001;
    this.grid.visible = true;
    this.scene.add(this.grid);

    this.mixer = null;
    this.action = null;
    this.clip = null;
    this.speed = 1;
    this.playing = false;
    this.loop = true;
    this.fps = 60;
    this._last = 0;
    this._raf = 0;
    this._dead = false;
    this.stats = { triangles: 0, meshes: 0, bones: 0, clips: [] };
    this.ready = false;
    this.settings = { background: "#1a1a1a", sensitivity: "normal", resolution: "auto", fps: 60, ...settings };
    this.apply(this.settings);

    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(container);
    this.resize();
    this._raf = requestAnimationFrame(now => this._loop(now));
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
    const w = Math.max(1, this.container.clientWidth);
    const h = Math.max(1, this.container.clientHeight);
    let ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (RES_H[this.resolution]) ratio = Math.max(0.25, Math.min(3, RES_H[this.resolution] / h));
    this.renderer.setPixelRatio(ratio);
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  clear() {
    this.root.traverse(o => {
      if (o.geometry) o.geometry.dispose();
      if (o.material) {
        (Array.isArray(o.material) ? o.material : [o.material]).forEach(m => {
          for (const v of Object.values(m)) if (v && v.isTexture) v.dispose();
          m.dispose?.();
        });
      }
    });
    this.root.clear();
    if (this.mixer) {
      this.mixer.stopAllAction();
      this.mixer = null;
    }
    this.action = null;
    this.clip = null;
    this.playing = false;
    this.ready = false;
  }

  async load(url) {
    this.ready = false;
    const gltf = await new GLTFLoader().loadAsync(url);
    this.clear();
    this.root.add(gltf.scene);

    let tris = 0;
    let meshes = 0;
    let bones = 0;
    gltf.scene.traverse(o => {
      if (o.isMesh || o.isSkinnedMesh) {
        meshes++;
        const g = o.geometry;
        tris += (g.index ? g.index.count : g.attributes.position.count) / 3;
        o.frustumCulled = false;
      }
      if (o.isBone) bones++;
    });

    this.stats = {
      triangles: Math.round(tris),
      meshes,
      bones,
      clips: gltf.animations.map(a => ({ name: a.name, duration: a.duration }))
    };

    if (gltf.animations.length) {
      this.mixer = new THREE.AnimationMixer(gltf.scene);
      this.clip = gltf.animations[0];
      this.action = this.mixer.clipAction(this.clip);
      this.action.setLoop(this.loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
      this.action.clampWhenFinished = true;
      this.action.play();
      this.playing = true;
      this.fitAnimated();
    } else {
      this.fit();
    }
    this.ready = true;
    return this.stats;
  }

  fit() { this._frame(new THREE.Box3().setFromObject(this.root, true)); }

  resetCamera() { this.fit(); }

  setGridVisible(visible) { this.grid.visible = Boolean(visible); }

  setWireframe(enabled) {
    this.root.traverse(o => {
      if (o.isMesh || o.isSkinnedMesh) {
        const mats = Array.isArray(o.material) ? o.material : [o.material];
        mats.forEach(m => { if (m) m.wireframe = Boolean(enabled); });
      }
    });
  }

  setFov(degrees) {
    const fov = Math.max(20, Math.min(90, Number(degrees) || 45));
    this.camera.fov = fov;
    this.camera.updateProjectionMatrix();
  }

  _frame(box) {
    if (box.isEmpty()) return;
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.x, size.y, size.z) || 1;
    this.camera.near = radius / 1000;
    this.camera.far = radius * 100;
    this.camera.updateProjectionMatrix();
    this.camera.position.copy(center).add(new THREE.Vector3(radius * 0.9, radius * 0.55, radius * 1.5));
    this.controls.target.copy(center);
    this.controls.update();
    this.size = radius;
  }

  fitAnimated() {
    if (!this.action) return this.fit();
    const box = new THREE.Box3();
    const tmp = new THREE.Box3();
    const duration = this.clip.duration;
    for (let i = 0; i <= 16; i++) {
      this.action.time = duration * i / 16;
      this.mixer.update(0);
      this.root.updateMatrixWorld(true);
      tmp.setFromObject(this.root, true);
      if (!tmp.isEmpty()) box.union(tmp);
    }
    this.action.time = 0;
    this.mixer.update(0);
    this.root.updateMatrixWorld(true);
    this._frame(box);
  }

  showSkeleton(points, bones) {
    this.clear();
    const positions = [];
    bones.forEach(([_name, parent], i) => {
      if (parent >= 0 && points[parent] && points[i]) positions.push(...points[parent], ...points[i]);
    });

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    this.root.add(new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({ color: 0x55a6ff })));

    const pointGeometry = new THREE.BufferGeometry();
    pointGeometry.setAttribute("position", new THREE.Float32BufferAttribute(points.flat(), 3));
    this.root.add(new THREE.Points(pointGeometry,
      new THREE.PointsMaterial({ color: 0xffb020, size: 4, sizeAttenuation: false })));

    this.stats = { triangles: 0, meshes: 0, bones: bones.length, clips: [] };
    this.fit();
    this.ready = true;
  }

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
    this._raf = requestAnimationFrame(time => this._loop(time));
    const minimum = 1000 / this.fps;
    if (now - this._last < minimum - 1) return;
    const dt = Math.min(0.1, (now - (this._last || now)) / 1000);
    this._last = now;
    if (this.mixer && this.playing) this.mixer.update(dt * this.speed);
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  async record({ fps = 30, bitrate = 8_000_000, onProgress } = {}) {
    if (!this.action) throw new Error("animation load nahi hai");
    if (typeof MediaRecorder === "undefined" || !this.canvas.captureStream) throw new Error("is browser me video record support nahi hai");
    const mime = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm"].find(m => MediaRecorder.isTypeSupported(m));
    if (!mime) throw new Error("webm video support nahi hai");

    const previousFps = this.fps;
    const previousSpeed = this.speed;
    const previousLoop = this.loop;
    this.fps = Math.max(this.fps, fps);
    this.speed = 1;
    this.setLoop(true);
    this.seek(0);
    this.play();

    const recorder = new MediaRecorder(this.canvas.captureStream(fps), { mimeType: mime, videoBitsPerSecond: bitrate });
    const chunks = [];
    recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
    const done = new Promise(resolve => { recorder.onstop = resolve; });
    recorder.start(250);

    const total = Math.max(0.5, this.duration);
    const started = performance.now();
    await new Promise(resolve => {
      const tick = () => {
        const progress = Math.min(1, (performance.now() - started) / 1000 / total);
        onProgress?.(progress);
        progress >= 1 ? resolve() : setTimeout(tick, 100);
      };
      tick();
    });

    recorder.stop();
    await done;
    this.fps = previousFps;
    this.speed = previousSpeed;
    this.setLoop(previousLoop);
    return new Blob(chunks, { type: mime.split(";")[0] });
  }

  dispose() {
    this._dead = true;
    cancelAnimationFrame(this._raf);
    this._ro.disconnect();
    this.clear();
    this.controls.dispose();
    this.renderer.dispose();
    this.canvas.remove();
  }
}
