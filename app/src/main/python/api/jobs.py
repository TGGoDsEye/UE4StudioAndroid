# -*- coding: utf-8 -*-
"""api/jobs.py - lambe kaam (PAK sync, resolve) background me, progress poll ke saath."""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from core.types import jsonable


class JobManager:
    def __init__(self, api, workers=2, keep=100):
        self._api, self._keep = api, keep
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ue4job")
        self._jobs = {}
        self._lock = threading.Lock()

    def start(self, path, params=None):
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "path": path, "state": "queued", "progress": {"done": 0, "total": 0, "label": ""},
               "result": None, "started": time.time(), "finished": None}
        with self._lock:
            self._jobs[jid] = job
            while len(self._jobs) > self._keep:                      # sabse purana hatao (finished wale pehle)
                old = next((k for k, v in self._jobs.items() if v["state"] in ("done", "error")), next(iter(self._jobs)))
                self._jobs.pop(old)
        self._pool.submit(self._run, job, path, params or {})
        return jid

    def _run(self, job, path, params):
        def progress(done, total, label=""):
            job["progress"] = {"done": done, "total": total, "label": label}
        job["state"] = "running"
        try:
            res = self._api.run(path, params, progress=progress)
            job["result"] = jsonable(res.to_dict())
            job["state"] = "done"
        except Exception as exc:                                     # registry exception nahi uchhalta; phir bhi safe
            job["result"] = {"ok": False, "error": {"code": "internal", "message": str(exc), "hint": None, "detail": {}}}
            job["state"] = "error"
        job["finished"] = time.time()

    def get(self, jid):
        job = self._jobs.get(jid)
        return dict(job) if job else None

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
