// api.js - server ke saath baat. UI sirf yahin se /api/... call karta hai.
const TOKEN = document.querySelector('meta[name="api-token"]').content;

export class ApiError extends Error {
  constructor(err, status) {
    super(err.message || "error");
    this.code = err.code; this.hint = err.hint || null; this.detail = err.detail || {}; this.status = status;
  }
}

function qs(params) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v === undefined || v === null || v === "") continue;
    p.set(k, Array.isArray(v) ? v.join(",") : String(v));
  }
  return p.toString();
}

/** href/src ke liye URL (img, audio, GLB, download). Token query me jata hai. */
export function url(path, params = {}) {
  return `/api/${path}?${qs({ ...params, t: TOKEN })}`;
}

export async function call(path, params = {}, full = false) {
  const complex = Object.values(params).some(v => v !== null && typeof v === "object");
  const init = { headers: { "X-Token": TOKEN } };
  let u = `/api/${path}`;
  if (complex) { init.method = "POST"; init.body = JSON.stringify(params); init.headers["Content-Type"] = "application/json"; }
  else { const q = qs(params); if (q) u += "?" + q; }
  let res;
  try { res = await fetch(u, init); } catch (e) { throw new ApiError({ code: "network", message: "server se connection nahi hua" }, 0); }
  let body;
  try { body = await res.json(); } catch { throw new ApiError({ code: "internal", message: "server ka jawab samajh nahi aaya (HTTP " + res.status + ")" }, res.status); }
  if (!body.ok) throw new ApiError(body.error, res.status);
  return full ? { data: body.data, warnings: body.warnings || [] } : body.data;
}

/** Lamba kaam background job me; onProgress({done,total,label}). Result data lautata hai. */
export async function job(path, params = {}, onProgress) {
  const res = await fetch(`/api/_start/${path}`, { method: "POST", headers: { "X-Token": TOKEN, "Content-Type": "application/json" }, body: JSON.stringify(params) });
  const start = await res.json();
  if (!start.ok) throw new ApiError(start.error, res.status);
  const id = start.data.job;
  for (;;) {
    await new Promise(r => setTimeout(r, 150));
    const j = await call("_job", { id });
    if (onProgress) onProgress(j.progress);
    if (j.state === "done" || j.state === "error") {
      if (!j.result.ok) throw new ApiError(j.result.error, 200);
      return j.result.data;
    }
  }
}

/** File upload (progress ke saath): kind = "pak" | "video". */
export function upload(kind, file, name, onProgress, overwrite = false) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/_upload/${kind}?${qs({ name, overwrite: overwrite ? 1 : "" })}`);
    xhr.setRequestHeader("X-Token", TOKEN);
    xhr.upload.onprogress = e => { if (e.lengthComputable && onProgress) onProgress(e.loaded, e.total); };
    xhr.onerror = () => reject(new ApiError({ code: "network", message: "upload fail (connection)" }, 0));
    xhr.onload = () => {
      let body; try { body = JSON.parse(xhr.responseText); } catch { return reject(new ApiError({ code: "internal", message: "upload ka jawab galat" }, xhr.status)); }
      body.ok ? resolve(body.data) : reject(new ApiError(body.error, xhr.status));
    };
    xhr.send(file);
  });
}
