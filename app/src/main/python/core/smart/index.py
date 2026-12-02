# -*- coding: utf-8 -*-
"""
core/smart/index.py - smart search ka index.

Saare PAK ka index ek SQLite file me (index folder). App start pe `sync(pak_dir)`: sirf naye/badle PAK dobara padhe jate
hain, hataye hue PAK ke rows hat jate hain. Phir `find` / `find_package` / `search` millisecond me jawab dete hain.

Priority: jis PAK ka naam/number bada (patch number), wo jeetta hai jab ek hi file kayi PAK me ho.
"""
import os
import posixpath
import re
import sqlite3
import struct
import threading
import time
from dataclasses import dataclass

from ..pak import Entry, PakFormatError, scan_pak
from .names import PKG_EXTS, normalize_pkg, pkg_name, split_ext

SCHEMA = """
CREATE TABLE IF NOT EXISTS paks(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE, path TEXT, size INTEGER, mtime_ns INTEGER,
  version INTEGER, mount TEXT, stem_ok INTEGER, variant TEXT, hash_ok INTEGER,
  nfiles INTEGER, prio INTEGER DEFAULT 0, prio_override INTEGER, error TEXT, zdict BLOB, indexed_at REAL);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, pak_id INTEGER NOT NULL, path TEXT, lpath TEXT, pkg TEXT, ext TEXT, base TEXT,
  offset INTEGER, size INTEGER, usize INTEGER, cm INTEGER, em INTEGER, key_id INTEGER, bsize INTEGER, blocks BLOB);
CREATE INDEX IF NOT EXISTS ix_files_lpath ON files(lpath);
CREATE INDEX IF NOT EXISTS ix_files_pkg   ON files(pkg);
CREATE INDEX IF NOT EXISTS ix_files_base  ON files(base);
CREATE INDEX IF NOT EXISTS ix_files_pak   ON files(pak_id);
CREATE TABLE IF NOT EXISTS cache(
  lpath TEXT PRIMARY KEY, pak_name TEXT, offset INTEGER, usize INTEGER);
CREATE TABLE IF NOT EXISTS class_info(
  file_id INTEGER PRIMARY KEY, pkg TEXT, cls TEXT, category TEXT, classes TEXT, skel_name TEXT, skel_pkg TEXT, err TEXT);
CREATE INDEX IF NOT EXISTS ix_class_cls  ON class_info(cls);
CREATE INDEX IF NOT EXISTS ix_class_cat  ON class_info(category);
CREATE INDEX IF NOT EXISTS ix_class_skel ON class_info(skel_pkg);
CREATE INDEX IF NOT EXISTS ix_class_pkg  ON class_info(pkg);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""
INDEX_VERSION = "2"


@dataclass
class Hit:
    id: int
    path: str
    pak_id: int
    pak_name: str
    pak_path: str
    pkg: str
    ext: str
    entry: Entry


@dataclass
class SyncReport:
    added: list
    updated: list
    removed: list
    unchanged: list
    failed: list           # [(name, reason)]
    seconds: float

    def as_dict(self):
        return {"added": self.added, "updated": self.updated, "removed": self.removed,
                "unchanged": self.unchanged, "failed": [{"pak": n, "error": e} for n, e in self.failed],
                "seconds": round(self.seconds, 3)}


def _pack_blocks(blocks):
    flat = [v for b in blocks for v in b]
    return struct.pack("<%dQ" % len(flat), *flat) if flat else b""


def _unpack_blocks(blob):
    if not blob:
        return ()
    flat = struct.unpack("<%dQ" % (len(blob) // 8), blob)
    return tuple(zip(flat[0::2], flat[1::2]))


def _name_key(name):
    nums = tuple(int(x) for x in re.findall(r"\d+", name))
    return nums


class PakIndex:
    def __init__(self, db_path):
        self.db_path = os.fspath(db_path)
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._tl = threading.local()
        self._wlock = threading.RLock()
        with self._wlock:
            c = self._c()
            c.executescript(SCHEMA)
            row = c.execute("SELECT v FROM meta WHERE k='index_version'").fetchone()
            if row is None:
                c.execute("INSERT INTO meta VALUES('index_version', ?)", (INDEX_VERSION,))
            elif row[0] != INDEX_VERSION:                 # purana format -> sab dobara
                c.executescript("DELETE FROM files; DELETE FROM paks; DELETE FROM cache; DELETE FROM class_info;")
                c.execute("UPDATE meta SET v=? WHERE k='index_version'", (INDEX_VERSION,))
            c.commit()

    def _c(self):
        c = getattr(self._tl, "c", None)
        if c is None:
            c = sqlite3.connect(self.db_path, timeout=30)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            self._tl.c = c
        return c

    # ------------------------------------------------------------ sync
    def sync(self, pak_dir, progress=None, force=False, recursive=False):
        t0 = time.time()
        pak_dir = os.fspath(pak_dir)
        present = {}
        if os.path.isdir(pak_dir):
            walker = os.walk(pak_dir) if recursive else [(pak_dir, [], os.listdir(pak_dir))]
            for root, _, names in walker:
                for n in names:
                    if n.lower().endswith(".pak"):
                        p = os.path.join(root, n)
                        st = os.stat(p)
                        present[n] = (p, st.st_size, st.st_mtime_ns)
        with self._wlock:
            c = self._c()
            known = {r[0]: r for r in c.execute("SELECT name,size,mtime_ns,error,id FROM paks")}
            rep = SyncReport([], [], [], [], [], 0.0)
            for gone in sorted(set(known) - set(present)):
                pid = known[gone][4]
                c.execute("DELETE FROM files WHERE pak_id=?", (pid,))
                c.execute("DELETE FROM paks WHERE id=?", (pid,))
                rep.removed.append(gone)
            todo = []
            for name in sorted(present):
                p, size, mt = present[name]
                k = known.get(name)
                if k and not force and k[1] == size and k[2] == mt:
                    rep.unchanged.append(name)
                else:
                    todo.append(name)
            for i, name in enumerate(todo):
                if progress:
                    progress(i, len(todo), name)
                p, size, mt = present[name]
                was_known = name in known
                try:
                    sc = scan_pak(p)
                    err = None
                except (PakFormatError, OSError) as exc:
                    sc, err = None, str(exc)
                if was_known:
                    c.execute("DELETE FROM files WHERE pak_id=?", (known[name][4],))
                    c.execute("DELETE FROM paks WHERE id=?", (known[name][4],))
                cur = c.execute(
                    "INSERT INTO paks(name,path,size,mtime_ns,version,mount,stem_ok,variant,hash_ok,nfiles,error,zdict,indexed_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (name, p, size, mt, sc.version if sc else None, sc.mount if sc else None,
                     int(sc.stem_ok) if sc else None, sc.variant if sc else None, int(sc.hash_ok) if sc else None,
                     len(sc.entries) if sc else 0, err, sc.zdict if sc else None, time.time()))
                pid = cur.lastrowid
                if sc:
                    rows = []
                    for e in sc.entries:
                        lp = e.path.lower()
                        _b, ext = split_ext(lp)
                        rows.append((pid, e.path, lp, pkg_name(lp), ext, posixpath.splitext(posixpath.basename(lp))[0], e.offset, e.size, e.usize, e.cm, e.em,
                                     e.key_id, e.bsize, _pack_blocks(e.blocks)))
                    c.executemany("INSERT INTO files(pak_id,path,lpath,pkg,ext,base,offset,size,usize,cm,em,key_id,bsize,blocks)"
                                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                    (rep.updated if was_known else rep.added).append(name)
                else:
                    rep.failed.append((name, err))
                    if was_known:
                        rep.updated.append(name)
            self._recompute_prio(c)
            c.execute("DELETE FROM class_info WHERE file_id NOT IN (SELECT id FROM files)")        # hataye/reindex hue PAK ki class rows
            c.commit()
            if progress:
                progress(len(todo), len(todo), "")
        rep.seconds = time.time() - t0
        return rep

    def _recompute_prio(self, c):
        rows = c.execute("SELECT id,name,mtime_ns FROM paks").fetchall()
        rows.sort(key=lambda r: (_name_key(r[1]), r[2], r[1]))
        for rank, r in enumerate(rows):
            c.execute("UPDATE paks SET prio=? WHERE id=?", (rank, r[0]))

    def set_priority(self, pak_name, value):
        """Manual priority (bada number = pehle). None = automatic.
        Automatic rank 0..n-1 hota hai (n = PAK ki ginti, naya patch = bada). Manual value usi scale pe hai:
        1000 = hamesha sabse pehle, -1 = sabse aakhir me."""
        with self._wlock:
            c = self._c()
            c.execute("UPDATE paks SET prio_override=? WHERE name=?", (value, pak_name))
            c.commit()

    # ------------------------------------------------------------ queries
    _SEL = ("SELECT f.id,f.path,f.pak_id,p.name,p.path,f.pkg,f.ext,f.offset,f.size,f.usize,f.cm,f.em,f.key_id,f.bsize,f.blocks "
            "FROM files f JOIN paks p ON p.id=f.pak_id ")
    _ORDER = " ORDER BY COALESCE(p.prio_override, p.prio) DESC, p.name DESC"

    def _hit(self, r):
        e = Entry(path=r[1], offset=r[7], size=r[8], usize=r[9], cm=r[10], em=r[11], key_id=r[12], bsize=r[13],
                  blocks=_unpack_blocks(r[14]))
        return Hit(id=r[0], path=r[1], pak_id=r[2], pak_name=r[3], pak_path=r[4], pkg=r[5], ext=r[6], entry=e)

    def find(self, vpath):
        """Exact path (case-insensitive). Best PAK pehle."""
        q = self._SEL + "WHERE f.lpath=?" + self._ORDER
        return [self._hit(r) for r in self._c().execute(q, (vpath.replace("\\", "/").lstrip("/").lower(),))]

    # ------------------------------------------------------------ asset-class index (core/smart/classify.py bharta hai)
    _EFF = ("f.id = (SELECT f2.id FROM files f2 JOIN paks p2 ON p2.id=f2.pak_id WHERE f2.pkg=%(pkg)s AND f2.ext IN ('.uasset','.umap') "
            "ORDER BY COALESCE(p2.prio_override, p2.prio) DESC, p2.name DESC LIMIT 1)")
    _PENDING = ("FROM files f WHERE f.ext IN ('.uasset','.umap') AND f.pkg IS NOT NULL AND NOT EXISTS (SELECT 1 FROM class_info c WHERE c.file_id=f.id) AND "
                + _EFF % {"pkg": "f.pkg"})

    def class_pending_count(self):
        return self._c().execute("SELECT COUNT(*) " + self._PENDING).fetchone()[0]

    def class_pending_ids(self, limit):
        return [r[0] for r in self._c().execute("SELECT f.id " + self._PENDING + " ORDER BY f.id LIMIT ?", (max(0, limit),))]

    def hit_by_id(self, file_id):
        r = self._c().execute(self._SEL + "WHERE f.id=?", (file_id,)).fetchone()
        return self._hit(r) if r else None

    def class_put(self, rows):
        with self._wlock:
            c = self._c()
            c.executemany("INSERT OR REPLACE INTO class_info(file_id,pkg,cls,category,classes,skel_name,skel_pkg,err) VALUES(?,?,?,?,?,?,?,?)", rows)
            c.commit()

    def class_for_ids(self, file_ids):
        """{file_id: (cls, category, skel_name, skel_pkg)} - jo classify ho chuke hain wahi."""
        ids = list(file_ids)
        out = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = "SELECT file_id, cls, category, skel_name, skel_pkg FROM class_info WHERE file_id IN (%s)" % ",".join("?" * len(chunk))
            for r in self._c().execute(q, chunk):
                out[r[0]] = r[1:]
        return out

    def class_clear(self):
        with self._wlock:
            c = self._c()
            c.execute("DELETE FROM class_info")
            c.commit()

    def class_types(self):
        """{total, classified, types: [{cls, category, count}]}  (sirf effective = best-PAK wali rows)"""
        c = self._c()
        total = c.execute("SELECT COUNT(DISTINCT pkg) FROM files WHERE ext IN ('.uasset','.umap') AND pkg IS NOT NULL").fetchone()[0]
        rows = c.execute("SELECT c.cls, c.category, COUNT(*) FROM class_info c JOIN files f ON f.id=c.file_id WHERE " + self._EFF % {"pkg": "c.pkg"}
                         + " GROUP BY c.cls, c.category ORDER BY COUNT(*) DESC").fetchall()
        return {"total": total, "classified": sum(r[2] for r in rows),
                "types": [{"cls": r[0], "category": r[1], "count": r[2]} for r in rows]}

    def class_browse(self, cls=None, category=None, q=None, skeleton=None, offset=0, limit=100):
        """(total, items). Filters: cls (exact), category, q (naam ka hissa, words AND), skeleton (skeleton package ya naam)."""
        where, args = [self._EFF % {"pkg": "c.pkg"}], []
        if cls:
            where.append("c.cls=?"); args.append(cls)
        if category:
            where.append("c.category=?"); args.append(category)
        if skeleton:
            sk = normalize_pkg(skeleton) if str(skeleton).startswith("/") else None
            if sk:
                where.append("c.skel_pkg=?"); args.append(sk)
            else:
                where.append("LOWER(c.skel_name)=?"); args.append(str(skeleton).lower())
        for w in [w for w in (q or "").lower().split() if w]:
            where.append("c.pkg LIKE ? ESCAPE '\\'"); args.append("%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        cond = " AND ".join(where)
        c = self._c()
        total = c.execute("SELECT COUNT(*) FROM class_info c JOIN files f ON f.id=c.file_id WHERE " + cond, args).fetchone()[0]
        rows = c.execute("SELECT c.pkg, c.cls, c.category, c.skel_name, c.skel_pkg, f.path, p.name, f.usize, c.err FROM class_info c JOIN files f ON f.id=c.file_id "
                         "JOIN paks p ON p.id=f.pak_id WHERE " + cond + " ORDER BY c.pkg LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        items = [{"pkg": r[0], "name": posixpath.splitext(posixpath.basename(r[5]))[0], "cls": r[1], "category": r[2], "skeleton": r[3], "skeleton_pkg": r[4],
                  "path": r[5], "pak": r[6], "size": r[7], "err": r[8]} for r in rows]
        return total, items

    def find_by_name(self, name):
        """Package file ka naam (bina extension, case-insensitive) -> uasset/umap hits, best PAK pehle."""
        q = self._SEL + "WHERE f.base=? AND f.ext IN ('.uasset', '.umap')" + self._ORDER
        return [self._hit(r) for r in self._c().execute(q, (str(name).lower(),))]

    def find_package_files(self, pkg):
        """Ek package ki saari files, har extension ki sabse achhi (aur ek hi PAK ki jab ho sake)."""
        key = normalize_pkg(pkg)
        if not key:
            return [], False
        rows = [self._hit(r) for r in self._c().execute(self._SEL + "WHERE f.pkg=?" + self._ORDER, (key,))]
        if not rows:
            return [], False
        main = next((h for h in rows if h.ext in (".uasset", ".umap")), None)
        if main is None:
            main = rows[0]
        chosen = {h.ext: h for h in rows if h.pak_id == main.pak_id}
        mixed = False
        for h in rows:                                               # companion kisi aur PAK me ho to wahan se
            if h.ext not in chosen:
                chosen[h.ext] = h
                mixed = True
        order = {e: i for i, e in enumerate(PKG_EXTS)}
        return sorted(chosen.values(), key=lambda h: order.get(h.ext, 99)), mixed

    def search(self, text, limit=200, exts=None, companions=True):
        """Substring search (space se alag words, sab match hone chahiye). Best PAK pehle, ek path ek baar."""
        words = [w for w in text.lower().replace("\\", "/").split() if w]
        if not words:
            return []
        where = " AND ".join("f.lpath LIKE ? ESCAPE '\\'" for _ in words)
        args = ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words]
        if exts:
            where += " AND f.ext IN (%s)" % ",".join("?" * len(exts))
            args += list(exts)
        if not companions:                                           # .uexp/.ubulk/.uptnl package ke saath aati hain, alag item nahi
            where += " AND f.ext NOT IN ('.uexp', '.ubulk', '.uptnl')"
        q = self._SEL + "WHERE " + where + self._ORDER + " LIMIT ?"
        seen, out = set(), []
        for r in self._c().execute(q, args + [limit * 4]):
            h = self._hit(r)
            key = h.path.lower()
            if key not in seen:
                seen.add(key)
                out.append(h)
                if len(out) >= limit:
                    break
        return out

    def paks(self):
        cols = ["name", "path", "size", "version", "mount", "stem_ok", "variant", "hash_ok", "nfiles", "prio", "prio_override", "error"]
        return [dict(zip(cols, r)) for r in self._c().execute(
            "SELECT %s FROM paks ORDER BY COALESCE(prio_override, prio) DESC" % ",".join(cols))]

    def pak_zdict(self, pak_id):
        r = self._c().execute("SELECT zdict FROM paks WHERE id=?", (pak_id,)).fetchone()
        return r[0] if r else None

    def stats(self):
        c = self._c()
        return {"paks": c.execute("SELECT COUNT(*) FROM paks").fetchone()[0],
                "files": c.execute("SELECT COUNT(*) FROM files").fetchone()[0],
                "unique_paths": c.execute("SELECT COUNT(DISTINCT lpath) FROM files").fetchone()[0],
                "packages": c.execute("SELECT COUNT(DISTINCT pkg) FROM files WHERE pkg IS NOT NULL").fetchone()[0]}

    # ------------------------------------------------------------ cache manifest (resolver use karta hai)
    def cache_get(self, lpath):
        return self._c().execute("SELECT pak_name,offset,usize FROM cache WHERE lpath=?", (lpath,)).fetchone()

    def cache_put(self, lpath, pak_name, offset, usize):
        with self._wlock:
            c = self._c()
            c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?,?)", (lpath, pak_name, offset, usize))
            c.commit()

    def cache_clear(self):
        with self._wlock:
            c = self._c()
            c.execute("DELETE FROM cache")
            c.commit()
