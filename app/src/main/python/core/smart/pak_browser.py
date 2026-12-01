# -*- coding: utf-8 -*-
"""Read-only queries for the per-archive browser, using the existing SQLite index."""
import os


EXTENSION_LABELS = {
    ".uasset": "Unreal asset",
    ".umap": "Unreal map",
    ".uexp": "Export data",
    ".ubulk": "Bulk data",
    ".uptnl": "Optional bulk data",
    ".png": "Image texture",
    ".jpg": "Image texture",
    ".jpeg": "Image texture",
    ".dds": "DDS texture",
    ".crn": "Crunch texture",
    ".wem": "Wwise audio",
    ".bnk": "Wwise bank",
    ".ogg": "Audio",
    ".wav": "Audio",
}


def contents(index, pak_name, q="", offset=0, limit=50):
    """Return a page of entries belonging to one PAK, with any known class labels."""
    clauses = ["p.name = ?"]
    args = [pak_name]
    query = str(q or "").strip().lower()
    if query:
        clauses.append("LOWER(f.path) LIKE ? ESCAPE '\\'")
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args.append("%" + escaped + "%")
    where = " AND ".join(clauses)
    conn = index._c()

    pak = conn.execute(
        "SELECT name,size,nfiles,version,mount,variant,hash_ok,error FROM paks WHERE name=?",
        (pak_name,),
    ).fetchone()
    if pak is None:
        return None

    total = conn.execute(
        "SELECT COUNT(*) FROM files f JOIN paks p ON p.id=f.pak_id WHERE " + where,
        args,
    ).fetchone()[0]

    # Keep the leading fields identical to PakIndex._SEL so its hit conversion stays canonical.
    rows = conn.execute(
        "SELECT f.id,f.path,f.pak_id,p.name,p.path,f.pkg,f.ext,f.offset,f.size,f.usize,f.cm,f.em,f.key_id,f.bsize,f.blocks,"
        "ci.cls,ci.category,ci.err "
        "FROM files f JOIN paks p ON p.id=f.pak_id "
        "LEFT JOIN class_info ci ON ci.file_id=f.id WHERE " + where +
        " ORDER BY LOWER(f.path) LIMIT ? OFFSET ?",
        args + [limit, offset],
    ).fetchall()

    items = []
    for row in rows:
        hit = index._hit(row[:15])
        ext = (hit.ext or os.path.splitext(hit.path)[1]).lower()
        cls, category, class_error = row[15:18]
        if cls:
            label = cls
        elif ext in (".uasset", ".umap"):
            label = "Unclassified asset" if not class_error else "Asset (class read failed)"
        else:
            label = EXTENSION_LABELS.get(ext, (ext[1:].upper() + " file") if ext else "File")
        items.append({
            "path": hit.path,
            "pkg": hit.pkg,
            "ext": ext,
            "size": hit.entry.usize,
            "compressed_size": hit.entry.size,
            "cls": cls,
            "category": category or ("Unclassified" if ext in (".uasset", ".umap") else None),
            "type": label,
            "class_error": class_error,
        })

    return {
        "pak": {
            "name": pak[0], "size": pak[1], "nfiles": pak[2], "version": pak[3],
            "mount": pak[4], "variant": pak[5], "hash_ok": bool(pak[6]) if pak[6] is not None else None,
            "error": pak[7],
        },
        "total": total,
        "offset": offset,
        "items": items,
    }


def unclassified_ids(index, pak_name, limit=100):
    """Get unclassified package-header IDs in this specific PAK (including older patches)."""
    return [row[0] for row in index._c().execute(
        "SELECT f.id FROM files f JOIN paks p ON p.id=f.pak_id "
        "LEFT JOIN class_info ci ON ci.file_id=f.id "
        "WHERE p.name=? AND f.ext IN ('.uasset','.umap') AND ci.file_id IS NULL "
        "ORDER BY f.id LIMIT ?",
        (pak_name, max(1, int(limit))),
    )]
