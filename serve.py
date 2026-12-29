#!/usr/bin/env python3
"""Local browser/editor for the wardrobe catalog.
    python3 ~/Documents/wardrobe/serve.py        → http://localhost:47615
Stdlib only. Binds to 127.0.0.1. Photos.app is only ever read.
Thumbnails come from the Photos library's own JPEG derivatives; HEIC-only
photos are converted with macOS `sips` into .cache/thumbs on first view.
Terminal (or whatever runs this) may need Full Disk Access to read the Photos library."""
import datetime as dt, json, os, re, shutil, subprocess, sys, types, urllib.parse, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import wardrobe as W

PORT = int(os.environ.get("WARDROBE_PORT", "47615"))
CACHE = os.path.join(W.DATA, "cache", "thumbs"); os.makedirs(CACHE, exist_ok=True)
STATUSES = ["owned", "on_order", "wishlist", "lent", "sold", "gifted", "retired", "lost", "unknown"]
OUTFIT_STATUSES = ["concept", "partial", "complete", "retired"]
CONDITIONS = ["new", "good", "worn", "repaired", "damaged", "retired", "passed on"]
EVENT_KINDS = ["ordered", "received", "acquired", "worn", "damaged", "repaired", "shined", "lent", "returned", "sold", "gifted", "retired", "lost", "note"]
TTYPE = {"W": "item", "O": "outfit", "E": "event"}

class HTTPError(Exception):
    def __init__(self, code, msg): super().__init__(msg); self.code = code

def rows(c, q, p=()): return [dict(r) for r in c.execute(q, p)]
def one(c, q, p=()):
    r = c.execute(q, p).fetchone(); return dict(r) if r else None
def now(): return dt.datetime.now().isoformat(timespec="seconds")

def hero(c, ttype, tid):
    """Thumbnail ref for a record: 'UUID' or 'UUID|x,y,w,h' when the hero link has a crop."""
    r = c.execute("""SELECT l.uuid, l.crop FROM photo_links l JOIN photos p ON p.uuid=l.uuid
        WHERE l.target_type=? AND l.target_id=? AND p.kind='photo'
        ORDER BY l.role='hero' DESC, p.favorite DESC, p.taken LIMIT 1""", (ttype, tid)).fetchone()
    if not r: return None
    return r[0] + ("|" + ",".join(f"{v:.4f}" for v in json.loads(r[1])) if r[1] else "")

def update(c, table, rid, data, key="id"):
    valid = W.cols(c, table); sets = {}
    for k, v in data.items():
        if k not in valid or k in (key, "created_at", "updated_at"): raise HTTPError(400, f"bad field {k}")
        if isinstance(v, str) and v.strip() == "": v = None
        if k == "attrs" and isinstance(v, dict): v = json.dumps({a: b for a, b in v.items() if b not in (None, "")}, ensure_ascii=False) if v else None
        if isinstance(v, bool): v = int(v)
        sets[k] = v
    if "updated_at" in valid: sets["updated_at"] = now()
    if not sets: return
    cur = c.execute(f"UPDATE {table} SET {', '.join(k + '=?' for k in sets)} WHERE {key}=?", (*sets.values(), rid))
    if cur.rowcount == 0: raise HTTPError(404, "not found")

def insert(c, table, data):
    valid = W.cols(c, table); d = {k: (None if v == "" else v) for k, v in data.items() if k in valid}
    c.execute(f"INSERT INTO {table}({','.join(d)}) VALUES({','.join('?' * len(d))})", tuple(d.values()))

def photo_list(c, uuids_q, p=()):
    return rows(c, f"""SELECT p.uuid, p.taken, p.album, p.keywords, p.favorite, p.kind, l.role, l.crop
        FROM photos p {uuids_q} ORDER BY l.role='hero' DESC, p.taken""", p)

# ---------------- handlers ----------------
def meta(c, q, b):
    return {"settings": W.settings(), "categories": W.categories(c), "category_renames": W.category_renames(c), "slots": W.SLOTS, "part_roles": W.PART_ROLES, "statuses": STATUSES, "outfit_statuses": OUTFIT_STATUSES,
            "conditions": CONDITIONS, "event_kinds": EVENT_KINDS,
            "makers": rows(c, "SELECT id,name FROM makers ORDER BY name COLLATE NOCASE"),
            "groups": rows(c, "SELECT g.id, g.name, g.default_item, (SELECT count(*) FROM items i WHERE i.group_id=g.id) n_members FROM item_groups g ORDER BY g.name COLLATE NOCASE"),
            "fit_configs": [r[0] for r in c.execute("SELECT DISTINCT fit_config FROM items WHERE fit_config IS NOT NULL UNION SELECT DISTINCT fit_config FROM outfits WHERE fit_config IS NOT NULL")],
            "events": rows(c, "SELECT id,name,start_date FROM events ORDER BY start_date DESC"),
            "counts": {**{t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("items", "outfits", "events", "makers", "photos")},
                       "issues": sum(1 for x in W.find_issues(c) if x["severity"] in ("problem", "warning"))}}

def items_list(c, q, b):
    sql = """SELECT i.id,i.name,i.category,i.subcategory,i.status,i.maker_id,i.maker_note,i.colours,i.material,i.storage_location,i.tags,i.needs_review,i.condition,
        i.part_of,i.part_role,i.group_id,i.created_at,i.updated_at,g.missing,
        (SELECT count(*) FROM items k WHERE k.part_of=i.id) n_parts FROM items i JOIN item_gaps g ON g.id=i.id WHERE 1"""
    p = []
    if q.get("q"):
        sql += " AND (i.id LIKE ? OR i.name LIKE ? OR coalesce(i.tags,'') LIKE ? OR coalesce(i.notes,'') LIKE ? OR coalesce(i.colours,'') LIKE ? OR coalesce(i.maker_id,'') LIKE ?)"; p += [f"%{q['q']}%"] * 6
    if q.get("category"): sql += " AND coalesce(i.category,'')=?"; p.append("" if q["category"] == "(none)" else q["category"])
    if q.get("status"): sql += " AND i.status=?"; p.append(q["status"])
    elif not q.get("all"): sql += " AND i.status NOT IN ('sold','gifted','retired','lost') AND coalesce(i.condition,'') NOT IN ('retired','passed on')"
    if q.get("review"): sql += " AND i.needs_review=1"
    if q.get("maker"): sql += " AND i.maker_id=?"; p.append(q["maker"])
    if q.get("part_of"): sql += " AND i.part_of=?"; p.append(q["part_of"])
    if q.get("group"): sql += " AND i.group_id=?"; p.append(q["group"])
    out = rows(c, sql + " ORDER BY CAST(substr(i.id,2) AS INT)", p)
    uses = W.outfit_uses(c)
    for r in out:
        r["hero"] = hero(c, "item", r["id"])
        r["n_outfits"] = len({u["outfit_id"] for u in uses.get(r["id"], []) if u["use"] in ("primary", "group")})
    return out

def req_view(c, q_):
    """A resolved requirement for display: ref, label, the piece that would be packed, and whether it's usable."""
    ref = q_["ref"]
    if ref.startswith("G"):
        g = one(c, "SELECT name FROM item_groups WHERE id=?", (ref,)) or {"name": "(deleted group)"}
        return {**q_, "kind": "group", "name": g["name"], "ok": q_["piece"] is not None,
                "piece_name": (one(c, "SELECT name FROM items WHERE id=?", (q_["piece"],)) or {}).get("name") if q_["piece"] else None,
                "hero": hero(c, "item", q_["piece"]) if q_["piece"] else None}
    it = one(c, "SELECT name,status,condition FROM items WHERE id=?", (ref,))
    return {**q_, "kind": "item", "name": it["name"] if it else "(deleted)", "status": it and it["status"], "condition": it and it["condition"],
            "ok": bool(it) and not W.item_gone(it), "hero": hero(c, "item", ref)}

def item_get(c, q, b, iid):
    r = one(c, "SELECT * FROM items WHERE id=?", (iid,))
    if not r: raise HTTPError(404, "no such item")
    r["attrs"] = json.loads(r["attrs"]) if r["attrs"] else {}
    r["missing"] = c.execute("SELECT missing FROM item_gaps WHERE id=?", (iid,)).fetchone()[0]
    r["history"] = rows(c, "SELECT * FROM item_events WHERE item_id=? ORDER BY coalesce(date,''), id", (iid,))
    r["outfits"] = [{"id": u["outfit_id"], "name": u["outfit_name"], "status": u["outfit_status"], "slot": u["slot"], "use": u["use"],
                     "primary_use": u["use"] in ("primary", "group"), "inherited": u["inherited"]} for u in W.outfit_uses(c).get(iid, [])]
    r["parts"] = rows(c, "SELECT id,name,part_role,category,status,condition FROM items WHERE part_of=? ORDER BY part_role, id", (iid,))
    r["active_uses"] = [o for o in r.get("outfits", []) if o["status"] != "retired"]
    for k in r["parts"]: k["hero"] = hero(c, "item", k["id"])
    r["group"] = group_get(c, q, {}, r["group_id"]) if r.get("group_id") else None
    r["requires"] = [req_view(c, x) for x in W.expand_requires(c, iid)]
    r["required_by"] = rows(c, """SELECT i.id, i.name, r.requires via FROM item_requires r JOIN items i ON i.id=r.item_id
                                  WHERE r.requires=? OR (r.requires LIKE 'G%' AND r.requires=?) ORDER BY i.id""", (iid, r.get("group_id") or ""))
    r["parent"] = one(c, "SELECT id,name,category FROM items WHERE id=?", (r["part_of"],)) if r["part_of"] else None
    if r["parent"]: r["parent"]["hero"] = hero(c, "item", r["part_of"])
    r["photos"] = photo_list(c, "JOIN photo_links l ON l.uuid=p.uuid AND l.target_type='item' AND l.target_id=?", (iid,))
    r["hero"] = hero(c, "item", iid)
    return r

def items_create(c, q, b):
    names = b.get("names") or [b.get("name")]; fields = b.get("fields", {}); made = []
    for n in [x.strip() for x in names if x and x.strip()]:
        i = W.next_id(c, "items")
        c.execute("INSERT INTO items(id,name,needs_review) VALUES(?,?,?)", (i, n, 1 if b.get("review") else 0))
        if fields: update(c, "items", i, dict(fields))
        made.append({"id": i, "name": n})
    return made

def item_patch(c, q, b, iid):
    if b.get("part_of"):
        if b["part_of"] == iid or iid in W.item_ancestors(c, b["part_of"]): raise HTTPError(400, "an item can't be a part of itself or of one of its own parts")
        if not c.execute("SELECT 1 FROM items WHERE id=?", (b["part_of"],)).fetchone(): raise HTTPError(404, "no such item " + b["part_of"])
    if "group_id" in b:
        if b["group_id"] and not c.execute("SELECT 1 FROM item_groups WHERE id=?", (b["group_id"],)).fetchone(): raise HTTPError(404, "no such group " + b["group_id"])
        c.execute("UPDATE item_groups SET default_item=NULL WHERE default_item=? AND id IS NOT ?", (iid, b["group_id"] or None))
    update(c, "items", iid, b); return item_get(c, q, {}, iid)

def item_require(c, q, b, iid):
    ref = (b.get("ref") or "").upper()
    if not c.execute("SELECT 1 FROM items WHERE id=?", (iid,)).fetchone(): raise HTTPError(404, "no such item")
    if not ref or not c.execute("SELECT 1 FROM items WHERE id=?" if ref.startswith("W") else "SELECT 1 FROM item_groups WHERE id=?", (ref,)).fetchone(): raise HTTPError(404, "no such item or group " + ref)
    if W.requires_cycle(c, iid, ref): raise HTTPError(400, f"{ref} already requires {iid} (directly or through other pieces)")
    c.execute("INSERT OR REPLACE INTO item_requires(item_id,requires,note) VALUES(?,?,?)", (iid, ref, b.get("note") or None))
    return item_get(c, q, {}, iid)
def item_unrequire(c, q, b, iid, ref):
    c.execute("DELETE FROM item_requires WHERE item_id=? AND requires=?", (iid, ref)); return item_get(c, q, {}, iid)

def item_delete(c, q, b, iid):
    r = one(c, "SELECT name FROM items WHERE id=?", (iid,))
    if not r: raise HTTPError(404, "no such item")
    c.execute("UPDATE outfit_slots SET want=coalesce(want, ?), item_id=NULL WHERE item_id=?", (f"(deleted {iid}) {r['name']}", iid))
    c.execute("UPDATE items SET part_of=NULL WHERE part_of=?", (iid,))
    c.execute("UPDATE item_groups SET default_item=NULL WHERE default_item=?", (iid,))
    c.execute("DELETE FROM item_requires WHERE item_id=? OR requires=?", (iid, iid))
    for col in ("alternates", "with_parts"):
        for sid, v in c.execute(f"SELECT id, {col} FROM outfit_slots WHERE ','||coalesce({col},'')||',' LIKE ?", (f"%,{iid},%",)).fetchall():
            c.execute(f"UPDATE outfit_slots SET {col}=? WHERE id=?", (",".join(x for x in v.split(",") if x and x != iid) or None, sid))
    for t, col in (("photo_links", "target_id"), ("item_events", "item_id")): c.execute(f"DELETE FROM {t} WHERE {col}=?", (iid,))
    c.execute("DELETE FROM items WHERE id=?", (iid,)); return {"deleted": iid}

def item_merge(c, q, b, iid):
    try: res = W.merge_items(c, iid, b.get("source") or "")
    except ValueError as e: raise HTTPError(400, str(e))
    return {**res, "item": item_get(c, q, {}, iid)}

def item_event(c, q, b, iid):
    kind = b.get("kind")
    if not kind: raise HTTPError(400, "kind required")
    if kind == "worn":
        if not W.log_worn(c, iid, b.get("date") or dt.date.today().isoformat(), b.get("event_id"), b.get("detail") or None):
            raise HTTPError(409, "already logged as worn on that date" + (" at that event" if b.get("event_id") else ""))
        return item_get(c, q, {}, iid)
    c.execute("INSERT INTO item_events(item_id,date,kind,detail,event_id) VALUES(?,?,?,?,?)",
              (iid, b.get("date") or dt.date.today().isoformat(), kind, b.get("detail") or None, b.get("event_id") or None))
    if kind in ("sold", "gifted", "retired", "lost", "lent"): c.execute("UPDATE items SET status=? WHERE id=?", (kind, iid))
    if kind in ("sold", "gifted"): c.execute("UPDATE items SET condition='passed on' WHERE id=?", (iid,))
    if kind == "retired": c.execute("UPDATE items SET condition='retired' WHERE id=?", (iid,))
    if kind in ("returned", "received", "acquired"): c.execute("UPDATE items SET status='owned' WHERE id=?", (iid,))
    if kind in ("damaged", "repaired"): c.execute("UPDATE items SET condition=? WHERE id=?", (kind, iid))
    return item_get(c, q, {}, iid)

def item_event_delete(c, q, b, eid): c.execute("DELETE FROM item_events WHERE id=?", (eid,)); return {"ok": 1}

# ---- interchangeable groups ----
def groups_list(c, q, b):
    out = rows(c, "SELECT * FROM item_groups ORDER BY name COLLATE NOCASE")
    for g in out: g.update(group_get(c, q, {}, g["id"]))
    return out
def group_get(c, q, b, gid):
    g = one(c, "SELECT * FROM item_groups WHERE id=?", (gid,))
    if not g: raise HTTPError(404, "no such group")
    g["members"] = W.group_members(c, gid)
    for m in g["members"]: m["hero"] = hero(c, "item", m["id"])
    g["pick"] = W.group_pick(c, gid)
    g["hero"] = hero(c, "item", g["pick"]) if g["pick"] else None
    g["outfits"] = rows(c, """SELECT DISTINCT s.outfit_id id, o.name, o.status, s.slot FROM outfit_slots s JOIN outfits o ON o.id=s.outfit_id
                              WHERE s.group_id=? ORDER BY CAST(substr(s.outfit_id,2) AS INT)""", (gid,))
    return g
def groups_create(c, q, b):
    name = (b.get("name") or "").strip()
    if not name: raise HTTPError(400, "name required")
    gid = W.next_id(c, "item_groups"); c.execute("INSERT INTO item_groups(id,name,notes) VALUES(?,?,?)", (gid, name, b.get("notes")))
    for i in b.get("members") or []: c.execute("UPDATE items SET group_id=?, updated_at=? WHERE id=?", (gid, now(), i))
    if b.get("default_item"): c.execute("UPDATE item_groups SET default_item=? WHERE id=?", (b["default_item"], gid))
    return group_get(c, q, {}, gid)
def group_patch(c, q, b, gid):
    d = b.get("default_item")
    if d and (one(c, "SELECT group_id FROM items WHERE id=?", (d,)) or {}).get("group_id") != gid: raise HTTPError(400, f"{d} isn't in this group")
    update(c, "item_groups", gid, b); return group_get(c, q, {}, gid)
def group_delete(c, q, b, gid):
    """Delete a group. Its members stay (just ungrouped); outfit slots that named the group get its usual pick, or become gaps."""
    g = one(c, "SELECT * FROM item_groups WHERE id=?", (gid,))
    if not g: raise HTTPError(404, "no such group")
    pick = W.group_pick(c, gid)
    c.execute("UPDATE outfit_slots SET item_id=?, want=CASE WHEN ? IS NULL THEN coalesce(want, ?) ELSE want END, group_id=NULL WHERE group_id=?",
              (pick, pick, f"(was group {gid}) {g['name']}", gid))
    if pick: c.execute("UPDATE OR IGNORE item_requires SET requires=? WHERE requires=?", (pick, gid))   # "any of the group" → its usual pick
    c.execute("DELETE FROM item_requires WHERE requires=?", (gid,))
    c.execute("UPDATE items SET group_id=NULL WHERE group_id=?", (gid,)); c.execute("DELETE FROM item_groups WHERE id=?", (gid,))
    return {"deleted": gid, "slots_given": pick}

def outfits_list(c, q, b):
    sql = """SELECT o.*, (SELECT count(*) FROM wears w WHERE w.outfit_id=o.id) n_wears,
        (SELECT count(*) FROM outfits v WHERE v.variant_of=o.id) n_variants FROM outfits o WHERE 1"""
    p = []
    if q.get("q"): sql += " AND (o.name LIKE ? OR coalesce(o.tags,'') LIKE ? OR coalesce(o.concept,'') LIKE ? OR coalesce(o.character,'') LIKE ?)"; p += [f"%{q['q']}%"] * 4
    if q.get("status"): sql += " AND o.status=?"; p.append(q["status"])
    out = rows(c, sql + " ORDER BY CAST(substr(o.id,2) AS INT)", p)
    nm = {r[0]: r[1] for r in c.execute("SELECT id, name FROM items")}
    gn = {r[0]: r[1] for r in c.execute("SELECT id, name FROM item_groups")}
    for r in out:
        live = W.live_slots(c, r["id"])
        r["hero"] = hero(c, "outfit", r["id"]) or (hero(c, "outfit", r["variant_of"]) if r["variant_of"] else None)
        r["items"] = [{"slot": s["slot"], "item_id": s["item_id"], "group_id": s.get("group_id"), "name": nm.get(s["item_id"]) or gn.get(s.get("group_id"))} for s in live]
        r["n_slots"] = len(live); r["n_gaps"] = sum(1 for s in live if s["item_id"] is None and not s.get("group_id") and s["required"])
        r["n_changes"] = sum(1 for s in W.effective_slots(c, r["id"]) if s["origin"] in ("override", "removed") or (s["origin"] == "own" and r["variant_of"]))
    if q.get("item"):
        g = (one(c, "SELECT group_id FROM items WHERE id=?", (q["item"],)) or {}).get("group_id")
        out = [r for r in out if any(s["item_id"] == q["item"] or (g and s["group_id"] == g) for s in r["items"])]
    return out

def outfit_get(c, q, b, oid):
    r = one(c, "SELECT * FROM outfits WHERE id=?", (oid,))
    if not r: raise HTTPError(404, "no such outfit")
    def ann(s):   # item details for a slot row (and for the base row it replaces)
        it = one(c, "SELECT name,status,condition,needs_review FROM items WHERE id=?", (s["item_id"],)) if s.get("item_id") else None
        s.update({"item_name": it and it["name"], "item_status": it and it["status"], "item_condition": it and it["condition"],
                  "item_review": it and it["needs_review"], "hero": hero(c, "item", s["item_id"]) if s.get("item_id") else None,
                  "item_has_parts": bool(s.get("item_id") and c.execute("SELECT 1 FROM items WHERE part_of=?", (s["item_id"],)).fetchone())})
        p = W.slot_piece(c, s) if "slot" in s else None
        s["requires"] = [req_view(c, x) for x in W.expand_requires(c, p)] if p else []
        if s.get("item_id"):
            g = one(c, "SELECT g.id, g.name FROM items i JOIN item_groups g ON g.id=i.group_id WHERE i.id=?", (s["item_id"],))
            s["item_group"] = g
        elif s.get("group_id"):
            g = one(c, "SELECT id, name, default_item FROM item_groups WHERE id=?", (s["group_id"],))
            s["group"] = g and {**g, "members": [{k: m[k] for k in ("id", "name", "status", "condition", "available", "ready", "default")} for m in W.group_members(c, g["id"])],
                                "pick": W.group_pick(c, g["id"])}
            s["hero"] = hero(c, "item", s["group"]["pick"]) if s["group"] and s["group"]["pick"] else None
        return s
    r["slots"] = []
    for s in W.effective_slots(c, oid):
        s = ann(s)
        if s.get("replaces"): s["replaces"] = ann({k: v for k, v in s["replaces"].items() if k != "replaces"})
        r["slots"].append(s)
    r["base"] = one(c, "SELECT id,name FROM outfits WHERE id=?", (r["variant_of"],)) if r["variant_of"] else None
    r["lineage"] = [one(c, "SELECT id,name FROM outfits WHERE id=?", (x,)) for x in W.outfit_ancestors(c, oid)]
    r["variants"] = rows(c, "SELECT id,name,status FROM outfits WHERE variant_of=? ORDER BY id", (oid,))
    for v in r["variants"]:
        eff = W.effective_slots(c, v["id"]); v["hero"] = hero(c, "outfit", v["id"])
        v["swapped"] = sum(1 for s in eff if s["origin"] == "override"); v["removed"] = sum(1 for s in eff if s["origin"] == "removed")
        v["added"] = sum(1 for s in eff if s["origin"] == "own")
    r["wears"] = rows(c, "SELECT w.*, e.name event_name FROM wears w LEFT JOIN events e ON e.id=w.event_id WHERE w.outfit_id=? ORDER BY w.date", (oid,))
    r["photos"] = photo_list(c, "JOIN photo_links l ON l.uuid=p.uuid AND l.target_type='outfit' AND l.target_id=?", (oid,))
    r["hero"] = hero(c, "outfit", oid); return r

def outfits_create(c, q, b):
    i = W.next_id(c, "outfits"); c.execute("INSERT INTO outfits(id,name,status) VALUES(?,?,?)", (i, b.get("name") or "New outfit", b.get("status") or "concept"))
    return {"id": i}
def outfit_patch(c, q, b, oid):
    if b.get("variant_of"):
        if b["variant_of"] == oid or oid in W.outfit_ancestors(c, b["variant_of"]): raise HTTPError(400, "an outfit can't be a variant of itself or of its own variants")
        if not c.execute("SELECT 1 FROM outfits WHERE id=?", (b["variant_of"],)).fetchone(): raise HTTPError(404, "no such outfit")
        W.detach_variant(c, oid)                       # start from what it looks like now
        W.attach_variant(c, oid, b.pop("variant_of"))  # then keep only its differences from the new base
    elif "variant_of" in b and not b["variant_of"]:    # leaving a family: keep what it looked like
        W.detach_variant(c, oid); b.pop("variant_of")
    update(c, "outfits", oid, b); return outfit_get(c, q, {}, oid)
def outfit_variant(c, q, b, oid):
    base = one(c, "SELECT * FROM outfits WHERE id=?", (oid,))
    if not base: raise HTTPError(404, "no such outfit")
    i = W.next_id(c, "outfits")
    c.execute("INSERT INTO outfits(id,name,status,variant_of,character,tags,fit_config) VALUES(?,?,?,?,?,?,?)",
              (i, b.get("name") or base["name"] + " — variant", b.get("status") or "concept", oid, base["character"], base["tags"], base["fit_config"]))
    return {"id": i}
def outfit_detach(c, q, b, oid): W.detach_variant(c, oid); return outfit_get(c, q, {}, oid)
def outfit_delete(c, q, b, oid):
    parent = c.execute("SELECT variant_of FROM outfits WHERE id=?", (oid,)).fetchone()
    for (v,) in c.execute("SELECT id FROM outfits WHERE variant_of=?", (oid,)).fetchall():   # children keep their look
        W.detach_variant(c, v)
    c.execute("DELETE FROM outfit_slots WHERE outfit_id=?", (oid,)); c.execute("DELETE FROM photo_links WHERE target_id=?", (oid,))
    c.execute("UPDATE wears SET outfit_id=NULL WHERE outfit_id=?", (oid,)); c.execute("DELETE FROM outfits WHERE id=?", (oid,)); return {"deleted": oid}
def as_slot_fill(b):
    """The pickers return W… or G…: a G… in item_id means 'any of that group'."""
    if str(b.get("item_id") or "").upper().startswith("G"): b = {**b, "group_id": b["item_id"].upper(), "item_id": None}
    if b.get("slot"): b = {**b, "slot": W.norm_slot(b["slot"])}
    return b
def slot_create(c, q, b, oid):
    b = as_slot_fill(b)
    if not b.get("slot"): raise HTTPError(400, "slot required")
    if b.get("base_slot_id"):   # an override in a variant: replace (item_id/want) or drop (removed=1) one of the base's pieces
        base = (one(c, "SELECT variant_of FROM outfits WHERE id=?", (oid,)) or {}).get("variant_of") or ""
        piece = next((e for e in W.effective_slots(c, base) if e["origin"] not in ("removed", "stale") and int(b["base_slot_id"]) in e["lineage"]), None)
        if not piece: raise HTTPError(400, "that piece isn't inherited by this outfit")
        b = {**b, "base_slot_id": piece["id"]}
        for k in piece["lineage"]: c.execute("DELETE FROM outfit_slots WHERE outfit_id=? AND base_slot_id=?", (oid, k))   # one override per piece
    insert(c, "outfit_slots", {"outfit_id": oid, "slot": b["slot"], "item_id": b.get("item_id"), "want": b.get("want"),
                                "required": 0 if b.get("required") in (0, False, "0") else 1, "alternates": b.get("alternates"), "notes": b.get("notes"),
                                "base_slot_id": b.get("base_slot_id"), "removed": 1 if b.get("removed") else 0, "with_parts": b.get("with_parts"),
                                "group_id": None if b.get("item_id") else b.get("group_id"), "pinned": 1 if b.get("pinned") else 0})
    return outfit_get(c, q, {}, oid)
def slot_patch(c, q, b, sid):
    b = as_slot_fill(b)
    if b.get("group_id"): b = {**b, "item_id": None, "with_parts": None, "pinned": 0}   # a group slot names no specific piece
    elif b.get("item_id"): b = {**b, "group_id": None}
    update(c, "outfit_slots", int(sid), b); oid = c.execute("SELECT outfit_id FROM outfit_slots WHERE id=?", (sid,)).fetchone()[0]
    return outfit_get(c, q, {}, oid)
def slot_delete(c, q, b, sid):
    try: oid = W.delete_slot(c, int(sid))
    except ValueError: raise HTTPError(404, "no such slot")
    return outfit_get(c, q, {}, oid)

def wear_create(c, q, b):
    oid = b.get("outfit_id"); items = b.get("items")
    if not items and oid: items = W.wear_items(c, oid, b.get("choose"))
    d = b.get("date") or dt.date.today().isoformat()
    c.execute("INSERT INTO wears(outfit_id,event_id,date,items,worked,failed,notes) VALUES(?,?,?,?,?,?,?)",
              (oid, b.get("event_id") or None, d, items, b.get("worked"), b.get("failed"), b.get("notes")))
    added, skipped = [], []
    if b.get("log_items", True):
        for it in (items or "").split(","):
            if it.startswith("W"): (added if W.log_worn(c, it, d, b.get("event_id"), oid) else skipped).append(it)
    return {"ok": 1, "logged": added, "already": skipped}
def wear_patch(c, q, b, wid): update(c, "wears", int(wid), b); return {"ok": 1}
def wear_delete(c, q, b, wid):
    """Delete a wear. With {"with_worn": true}, also remove the 'worn' history entries it created (same pieces, date and event)."""
    w = one(c, "SELECT * FROM wears WHERE id=?", (int(wid),))
    if not w: raise HTTPError(404, "no such wear")
    n = 0
    if b.get("with_worn"):
        for it in [x for x in (w["items"] or "").split(",") if x.startswith("W")]:
            n += c.execute("DELETE FROM item_events WHERE item_id=? AND kind='worn' AND coalesce(date,'')=coalesce(?,'') AND coalesce(event_id,'')=coalesce(?,'')",
                           (it, w["date"], w["event_id"])).rowcount
    c.execute("DELETE FROM wears WHERE id=?", (int(wid),)); return {"ok": 1, "worn_removed": n}

def events_list(c, q, b):
    out = rows(c, """SELECT e.*, (SELECT count(*) FROM wears w WHERE w.event_id=e.id) n_wears FROM events e
        ORDER BY coalesce(e.start_date,'') DESC""")
    for r in out:
        r["hero"] = hero(c, "event", r["id"])
        if not r["hero"] and r["photos_album"]:
            x = c.execute("SELECT uuid FROM photos p WHERE kind='photo' AND EXISTS (SELECT 1 FROM photo_albums pa WHERE pa.uuid=p.uuid AND (pa.album=? OR pa.album LIKE ?)) ORDER BY favorite DESC, taken LIMIT 1", (r["photos_album"], r["photos_album"] + "/%")).fetchone()
            r["hero"] = x[0] if x else None
    return out
def event_get(c, q, b, eid):
    r = one(c, "SELECT * FROM events WHERE id=?", (eid,))
    if not r: raise HTTPError(404, "no such event")
    r["wears"] = rows(c, "SELECT w.*, o.name outfit_name FROM wears w LEFT JOIN outfits o ON o.id=w.outfit_id WHERE w.event_id=? ORDER BY w.date", (eid,))
    r["children"] = rows(c, "SELECT id,name,start_date FROM events WHERE parent_id=? ORDER BY start_date", (eid,))
    r["photos"] = photo_list(c, "JOIN photo_links l ON l.uuid=p.uuid AND l.target_type='event' AND l.target_id=?", (eid,))
    return r
def events_create(c, q, b):
    i = W.next_id(c, "events"); c.execute("INSERT INTO events(id,name,kind) VALUES(?,?,?)", (i, b.get("name") or "New event", b.get("kind") or "event")); return {"id": i}
def event_patch(c, q, b, eid): update(c, "events", eid, b); return event_get(c, q, {}, eid)
def event_delete(c, q, b, eid):
    c.execute("UPDATE wears SET event_id=NULL WHERE event_id=?", (eid,)); c.execute("UPDATE events SET parent_id=NULL WHERE parent_id=?", (eid,))
    c.execute("UPDATE item_events SET event_id=NULL WHERE event_id=?", (eid,))
    c.execute("DELETE FROM photo_links WHERE target_id=?", (eid,)); c.execute("DELETE FROM events WHERE id=?", (eid,)); return {"deleted": eid}

DATE_PREFIX = re.compile(r"^(\d{4})(\d{2})(\d{2})?\s*(?:-\s*)?(.*)$")
def album_sources(c, q, b):
    """Albums AND folders from the Photos index, with photo counts, date ranges and any event already using them."""
    used = {r[0]: r[1] for r in c.execute("SELECT photos_album, id FROM events WHERE photos_album IS NOT NULL")}
    paths = {}
    for (a,) in c.execute("SELECT DISTINCT album FROM photo_albums"):
        parts = a.split("/")
        for i in range(2, len(parts) + 1): paths["/".join(parts[:i])] = i == len(parts) or paths.get("/".join(parts[:i]), False)
    out = []
    for path, is_album in sorted(paths.items()):
        n, first, last = c.execute("SELECT count(*), min(taken), max(taken) FROM photos p WHERE EXISTS (SELECT 1 FROM photo_albums pa WHERE pa.uuid=p.uuid AND (pa.album=? OR pa.album LIKE ?))", (path, path + "/%")).fetchone()
        out.append({"path": path, "folder": not is_album, "n": n, "first": first, "last": last, "event": used.get(path),
                    "suggest": suggest_event(path, first, last, used)})
    return out
def suggest_event(path, first, last, used=None):
    leaf = path.split("/")[-1].replace("\u2215", "/"); m = DATE_PREFIX.match(leaf); name, start = leaf, None
    if m and 1990 < int(m.group(1)) < 2100 and 1 <= int(m.group(2)) <= 12:
        name = m.group(4).strip(" -") or leaf
        start = f"{m.group(1)}-{m.group(2)}" + (f"-{m.group(3)}" if m.group(3) else "")
        if not m.group(3) and first and first.startswith(start): start = first[:10]   # month-only name: use real first photo date
    if not start and first: start = first[:10]
    end = last[:10] if last and first and last[:10] != (first or "")[:10] else None
    parent_path = "/".join(path.split("/")[:-1]); parent_id = (used or {}).get(parent_path)
    low = path.lower(); parent_low = parent_path.lower()
    if " trip" in parent_low or "travel/" in parent_low or parent_id: kind = "outing"
    elif "travel/" in low or " trip" in low: kind = "trip"
    elif "home studio" in low or "shoot" in low: kind = "shoot"
    else: kind = "event"
    return {"name": name, "start_date": start, "end_date": end, "kind": kind, "parent_id": parent_id}
def event_from_album(c, q, b):
    path = b.get("album")
    if not path: raise HTTPError(400, "album required")
    ex = c.execute("SELECT id FROM events WHERE photos_album=?", (path,)).fetchone()
    if ex and not b.get("force"): raise HTTPError(409, f"{ex[0]} already uses this album")
    n, first, last = c.execute("SELECT count(*), min(taken), max(taken) FROM photos p WHERE EXISTS (SELECT 1 FROM photo_albums pa WHERE pa.uuid=p.uuid AND (pa.album=? OR pa.album LIKE ?))", (path, path + "/%")).fetchone()
    if not n: raise HTTPError(404, "no photos under that album")
    used = {r[0]: r[1] for r in c.execute("SELECT photos_album, id FROM events WHERE photos_album IS NOT NULL")}
    s = {**suggest_event(path, first, last, used), **{k: v for k, v in b.items() if k in ("name", "kind", "start_date", "end_date", "location", "parent_id") and v}}
    i = W.next_id(c, "events")
    c.execute("INSERT INTO events(id,name,kind,start_date,end_date,location,parent_id,photos_album) VALUES(?,?,?,?,?,?,?,?)",
              (i, s["name"], s["kind"], s["start_date"], s.get("end_date"), s.get("location"), s.get("parent_id"), path))
    return {"id": i, **s}

def issues(c, q, b):
    """W.find_issues + ready-made fixes. A fix is {label, method, path, body} (run as-is), or {label, pick:'item', slot, method, path, field}
       (ask for an item first), or {label, nav} (go somewhere). Fixes only touch the outfit/item the issue is about."""
    nm = {r[0]: r[1] for r in c.execute("SELECT id, name FROM items")}
    oname = {r[0]: r[1] for r in c.execute("SELECT id, name FROM outfits")}
    def row(sid): return one(c, "SELECT * FROM outfit_slots WHERE id=?", (sid,)) or {}
    def minus(lst, x): return ",".join(v for v in (lst or "").split(",") if v and v != x) or None
    owned = lambda i: i in nm and not c.execute("SELECT 1 FROM items WHERE id=? AND (status IN ('sold','gifted','retired','lost') OR coalesce(condition,'') IN ('retired','passed on'))", (i,)).fetchone()
    out = []
    for x in W.find_issues(c):
        k, f = x["kind"], []
        o, sid, i = x.get("outfit_id"), x.get("slot_id"), x.get("item_id")
        r = row(sid) if sid else {}
        if k in ("gone-item", "damaged-item"):
            for alt in [a for a in (r.get("alternates") or "").split(",") if a and owned(a)]:
                f.append({"label": f"Use backup {alt} {nm.get(alt, '')}", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"item_id": alt, "alternates": minus(r.get("alternates"), alt)}})
            f.append({"label": "Swap…", "pick": "item", "slot": x["slot"], "method": "PATCH", "path": f"/api/slots/{sid}", "field": "item_id"})
            if k == "damaged-item": f.append({"label": "Log it repaired", "method": "POST", "path": f"/api/items/{i}/events", "body": {"kind": "repaired", "detail": "repaired (from Issues)"}})
            else: f.append({"label": "Make it a gap", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"item_id": None, "want": f"replacement for {nm.get(i, i)}"}})
            if k == "gone-item": f.append({"label": "Retire this outfit", "method": "PATCH", "path": f"/api/outfits/{o}", "body": {"status": "retired"}})
        elif k == "group-candidate":
            g = x["group_id"]; gname = one(c, "SELECT name FROM item_groups WHERE id=?", (g,))["name"]
            f.append({"label": f"Use group: any {gname}", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"group_id": g}})
            f.append({"label": f"Keep {i} specifically", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"pinned": 1}})
        elif k == "group-empty":
            f.append({"label": "Swap…", "pick": "item", "slot": x["slot"], "method": "PATCH", "path": f"/api/slots/{sid}", "field": "item_id"})
            f.append({"label": "Make it a gap", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"group_id": None, "want": "replacement for group " + x["group_id"]}})
            f.append({"label": "Retire this outfit", "method": "PATCH", "path": f"/api/outfits/{o}", "body": {"status": "retired"}})
        elif k == "group-default-gone":
            g = x["group_id"]
            for m in W.group_members(c, g):
                if m["ready"]: f.append({"label": f"Make {m['id']} {m['name']} the default", "method": "PATCH", "path": f"/api/groups/{g}", "body": {"default_item": m["id"]}})
            f.append({"label": "No default", "method": "PATCH", "path": f"/api/groups/{g}", "body": {"default_item": None}})
        elif k == "gone-required":
            f.append({"label": f"Open {i}'s requirements", "nav": f"#items:{i}"})
            f.append({"label": f"{i} no longer needs it", "method": "DELETE", "path": f"/api/items/{i}/requires/{x['required']}"} if c.execute(
                "SELECT 1 FROM item_requires WHERE item_id=? AND requires=?", (i, x["required"])).fetchone() else {"label": "Open the requiring piece", "nav": f"#items:{i}"})
            f.append({"label": "Retire this outfit", "method": "PATCH", "path": f"/api/outfits/{o}", "body": {"status": "retired"}})
        elif k == "stale-override":
            if x.get("removed"): f.append({"label": "Delete this leftover removal", "method": "DELETE", "path": f"/api/slots/{sid}"})
            else:
                f.append({"label": "Keep it as an addition", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"base_slot_id": None}})
                f.append({"label": "Delete it", "method": "DELETE", "path": f"/api/slots/{sid}"})
        elif k == "orphan-wear":
            wid = x["wear_id"]
            f.append({"label": "Attach to outfit…", "pick": "outfit", "method": "PATCH", "path": f"/api/wears/{wid}", "field": "outfit_id"})
            f.append({"label": "Delete this wear", "method": "DELETE", "path": f"/api/wears/{wid}"})
            if c.execute("SELECT items FROM wears WHERE id=?", (wid,)).fetchone()[0]:
                f.append({"label": "Delete it and its 'worn' entries", "method": "DELETE", "path": f"/api/wears/{wid}", "body": {"with_worn": True}})
        elif k == "gone-backup":
            f.append({"label": "Remove this backup", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"alternates": minus(r.get("alternates"), i)}})
        elif k == "gone-part":
            f.append({"label": "Remove this part", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"with_parts": minus(r.get("with_parts"), i)}})
            f.append({"label": "Retire this outfit", "method": "PATCH", "path": f"/api/outfits/{o}", "body": {"status": "retired"}})
        elif k == "stale-part":
            f.append({"label": "Remove this part", "method": "PATCH", "path": f"/api/slots/{sid}", "body": {"with_parts": minus(r.get("with_parts"), i)}})
        elif k == "gap-in-complete":
            f.append({"label": "Fill…", "pick": "item", "slot": x["slot"], "method": "PATCH", "path": f"/api/slots/{sid}", "field": "item_id"})
            f.append({"label": "Mark outfit partial", "method": "PATCH", "path": f"/api/outfits/{o}", "body": {"status": "partial"}})
        elif k == "empty-outfit":
            f.append({"label": "Mark it a concept", "method": "PATCH", "path": f"/api/outfits/{o}", "body": {"status": "concept"}})
        elif k == "dup-item":
            for s in x["slots"]:
                if s["origin"] in ("own", "override"):
                    f.append({"label": f"Remove from {s['slot']}", "method": "DELETE", "path": f"/api/slots/{s['slot_id']}"})
                elif s["origin"] == "inherited":
                    f.append({"label": f"Drop {s['slot']} in this variant", "method": "POST", "path": f"/api/outfits/{o}/slots", "body": {"slot": s["slot"], "base_slot_id": s["slot_id"], "removed": 1}})
        elif k == "unknown-maker":
            f.append({"label": "Clear the maker", "method": "PATCH", "path": f"/api/items/{i}", "body": {"maker_id": None}})
        elif k == "missing-parent":
            if o: f.append({"label": "Make it standalone", "method": "POST", "path": f"/api/outfits/{o}/detach"})
            elif i: f.append({"label": "Make it standalone", "method": "PATCH", "path": f"/api/items/{i}", "body": {"part_of": None}})
        elif k == "review":
            if x.get("n_items"): f.append({"label": f"Review {x['n_items']} items", "nav": "#items", "filter": {"review": True}})
            if x.get("n_outfits"): f.append({"label": f"Review {x['n_outfits']} outfits", "nav": "#outfits"})
        if x.get("outfit_retired") and x.get("affects"):
            x["text"] += " (base outfit is retired; its active variants still inherit this)"
            f = [g for g in f if g.get("label") != "Retire this outfit"]
            for v in x["affects"]:
                f.append({"label": f"Drop it in {v}", "method": "POST", "path": f"/api/outfits/{v}/slots", "body": {"slot": x["slot"], "base_slot_id": sid, "removed": 1}})
                f.append({"label": f"Retire {v}", "method": "PATCH", "path": f"/api/outfits/{v}", "body": {"status": "retired"}})
        x["fixes"] = f
        x["outfit_name"] = oname.get(o); x["item_name"] = nm.get(i)
        x["hero"] = hero(c, "item", i) if i else (hero(c, "outfit", o) if o else None)
        if x.get("group_id"): x["group_name"] = (one(c, "SELECT name FROM item_groups WHERE id=?", (x["group_id"],)) or {}).get("name")
        x["affects"] = [{"id": v, "name": oname.get(v)} for v in x.get("affects", [])]
        out.append(x)
    return {"kinds": {k: {"severity": v[0], "heading": v[1], "about": v[2]} for k, v in W.ISSUE_KINDS.items()}, "issues": out}

def categories_list(c, q, b):
    n = {r[0]: r[1] for r in c.execute("SELECT category, count(*) FROM items WHERE category IS NOT NULL GROUP BY category")}
    return [{"name": x, "n_items": n.get(x, 0)} for x in W.categories(c)]
def category_add(c, q, b):
    name = (b.get("name") or "").strip()
    if not name: raise HTTPError(400, "name required")
    if name in W.categories(c): raise HTTPError(409, f"'{name}' already exists")
    W.set_categories(c, W.categories(c) + [name]); return {"ok": 1}
def category_rename(c, q, b):
    try: n = W.rename_category(c, b.get("from") or "", b.get("to") or "")
    except ValueError as e: raise HTTPError(400, str(e))
    return {"items_changed": n}
def category_delete(c, q, b):
    name = b.get("name") or ""; to = b.get("merge_into")
    used = c.execute("SELECT count(*) FROM items WHERE category=?", (name,)).fetchone()[0]
    if to: return {"items_changed": W.rename_category(c, name, to)}
    if used: raise HTTPError(409, f"{used} item(s) use '{name}' — merge it into another category instead")
    W.set_categories(c, [x for x in W.categories(c) if x != name]); return {"ok": 1}

def makers_list(c, q, b):
    return rows(c, "SELECT m.*, (SELECT count(*) FROM items i WHERE i.maker_id=m.id) n_items FROM makers m ORDER BY name COLLATE NOCASE")
def makers_create(c, q, b):
    mid = re.sub(r"[^a-z0-9]+", "", (b.get("id") or b.get("name") or "").lower())
    if not mid or not b.get("name"): raise HTTPError(400, "name required")
    if c.execute("SELECT 1 FROM makers WHERE id=?", (mid,)).fetchone(): raise HTTPError(409, f"maker {mid} exists")
    insert(c, "makers", {**b, "id": mid}); return {"id": mid}
def maker_patch(c, q, b, mid): update(c, "makers", mid, b); return {"ok": 1}
def maker_delete(c, q, b, mid):
    """Delete a maker. With {"merge_into": other_id} its items move there first; otherwise their maker is cleared."""
    if not c.execute("SELECT 1 FROM makers WHERE id=?", (mid,)).fetchone(): raise HTTPError(404, "no such maker")
    to = b.get("merge_into") or None
    if to and (to == mid or not c.execute("SELECT 1 FROM makers WHERE id=?", (to,)).fetchone()): raise HTTPError(400, f"bad merge target {to}")
    n = c.execute("UPDATE items SET maker_id=?, updated_at=? WHERE maker_id=?", (to, now(), mid)).rowcount
    c.execute("DELETE FROM makers WHERE id=?", (mid,))
    return {"deleted": mid, "items_moved": n, "merged_into": to}

def queue(c, q, b):
    out = rows(c, """SELECT g.* FROM item_gaps g
        WHERE g.status IN ('owned','on_order','unknown') AND (g.missing!='' OR g.needs_review=1)""")
    uses = W.outfit_uses(c)
    for r in out: r["n_outfits"] = len({u["outfit_id"] for u in uses.get(r["id"], []) if u["use"] == "primary"})
    for r in out: r["score"] = r["n_outfits"] * 3 + r["needs_review"] * 2 + len(r["missing"].split()); r["hero"] = hero(c, "item", r["id"])
    return sorted(out, key=lambda r: -r["score"])

def albums(c, q, b):
    return rows(c, """SELECT pa.album, count(*) n, min(p.taken) first, max(p.taken) last FROM photo_albums pa JOIN photos p ON p.uuid=pa.uuid
        WHERE p.kind='photo' GROUP BY pa.album ORDER BY pa.album COLLATE NOCASE""")
def keywords(c, q, b):
    k = {}
    for (s,) in c.execute("SELECT keywords FROM photos WHERE keywords IS NOT NULL"):
        for w in s.split(","): k[w] = k.get(w, 0) + 1
    return sorted(([a, n] for a, n in k.items()), key=lambda x: x[0].lower())
def photos(c, q, b):
    sql = "SELECT p.*, (SELECT group_concat(l.target_id) FROM photo_links l WHERE l.uuid=p.uuid) linked FROM photos p WHERE 1"; prm = []
    if q.get("album"): sql += " AND EXISTS (SELECT 1 FROM photo_albums pa WHERE pa.uuid=p.uuid AND pa.album=?)"; prm.append(q["album"])
    if q.get("folder"): sql += " AND EXISTS (SELECT 1 FROM photo_albums pa WHERE pa.uuid=p.uuid AND pa.album LIKE ?)"; prm.append(q["folder"] + "/%")
    if q.get("keyword"): sql += " AND ','||p.keywords||',' LIKE ?"; prm.append(f"%,{q['keyword']},%")
    if q.get("unlinked"): sql += " AND NOT EXISTS (SELECT 1 FROM photo_links l WHERE l.uuid=p.uuid)"
    if q.get("favorites"): sql += " AND p.favorite=1"
    if not q.get("videos"): sql += " AND p.kind='photo'"
    return rows(c, sql + " ORDER BY p.taken LIMIT ?", prm + [int(q.get("limit", 600))])

def _tt(target):
    t = TTYPE.get((target or " ")[0])
    if not t: raise HTTPError(400, "bad target")
    return t
def link(c, q, b):
    t = _tt(b.get("target")); role = b.get("role") or "ref"
    if not c.execute(f"SELECT 1 FROM {t}s WHERE id=?", (b["target"],)).fetchone(): raise HTTPError(404, f"no such {t} {b['target']}")
    crop = b.get("crop")
    if crop is not None:
        if not (isinstance(crop, list) and len(crop) == 4 and all(isinstance(v, (int, float)) for v in crop)): raise HTTPError(400, "crop must be [x,y,w,h]")
        x, y, w, h = [min(max(float(v), 0.0), 1.0) for v in crop]
        if w < 0.02 or h < 0.02: raise HTTPError(400, "crop too small")
        crop = json.dumps([round(x, 4), round(y, 4), round(min(w, 1 - x), 4), round(min(h, 1 - y), 4)])
    if role == "hero": c.execute("UPDATE photo_links SET role='ref' WHERE target_id=? AND role='hero'", (b["target"],))
    for u in b.get("uuids", []):
        old = c.execute("SELECT crop FROM photo_links WHERE uuid=? AND target_id=?", (u, b["target"])).fetchone()
        keep = crop if "crop" in b else (old[0] if old else None)   # re-linking keeps an existing crop
        c.execute("INSERT OR REPLACE INTO photo_links(uuid,target_type,target_id,role,crop) VALUES(?,?,?,?,?)", (u, t, b["target"], role, keep))
    return {"ok": len(b.get("uuids", []))}
def unlink(c, q, b):
    for u in b.get("uuids", []): c.execute("DELETE FROM photo_links WHERE uuid=? AND target_id=?", (u, b.get("target")))
    return {"ok": 1}
def photos_sync(c, q, b):
    W.cmd_photos_sync(types.SimpleNamespace(roots=[])); return meta(c, q, b)

ROUTES = [
    ("GET", r"/api/meta", meta), ("GET", r"/api/items", items_list), ("POST", r"/api/items", items_create),
    ("GET", r"/api/items/(W\d+)", item_get), ("PATCH", r"/api/items/(W\d+)", item_patch), ("DELETE", r"/api/items/(W\d+)", item_delete),
    ("POST", r"/api/items/(W\d+)/events", item_event), ("POST", r"/api/items/(W\d+)/merge", item_merge),
    ("POST", r"/api/items/(W\d+)/requires", item_require), ("DELETE", r"/api/items/(W\d+)/requires/([WG]\d+)", item_unrequire), ("DELETE", r"/api/item-events/(\d+)", item_event_delete),
    ("GET", r"/api/groups", groups_list), ("POST", r"/api/groups", groups_create),
    ("GET", r"/api/groups/(G\d+)", group_get), ("PATCH", r"/api/groups/(G\d+)", group_patch), ("DELETE", r"/api/groups/(G\d+)", group_delete),
    ("GET", r"/api/outfits", outfits_list), ("POST", r"/api/outfits", outfits_create),
    ("GET", r"/api/outfits/(O\d+)", outfit_get), ("PATCH", r"/api/outfits/(O\d+)", outfit_patch), ("DELETE", r"/api/outfits/(O\d+)", outfit_delete),
    ("POST", r"/api/outfits/(O\d+)/slots", slot_create), ("POST", r"/api/outfits/(O\d+)/variant", outfit_variant), ("POST", r"/api/outfits/(O\d+)/detach", outfit_detach), ("PATCH", r"/api/slots/(\d+)", slot_patch), ("DELETE", r"/api/slots/(\d+)", slot_delete),
    ("POST", r"/api/wears", wear_create), ("PATCH", r"/api/wears/(\d+)", wear_patch), ("DELETE", r"/api/wears/(\d+)", wear_delete),
    ("GET", r"/api/events", events_list), ("POST", r"/api/events", events_create),
    ("GET", r"/api/album-sources", album_sources), ("POST", r"/api/events/from-album", event_from_album),
    ("GET", r"/api/events/(E\d+)", event_get), ("PATCH", r"/api/events/(E\d+)", event_patch), ("DELETE", r"/api/events/(E\d+)", event_delete),
    ("GET", r"/api/categories", categories_list), ("POST", r"/api/categories", category_add),
    ("POST", r"/api/categories/rename", category_rename), ("DELETE", r"/api/categories", category_delete),
    ("GET", r"/api/makers", makers_list), ("POST", r"/api/makers", makers_create), ("PATCH", r"/api/makers/([\w-]+)", maker_patch), ("DELETE", r"/api/makers/([\w-]+)", maker_delete),
    ("GET", r"/api/queue", queue), ("GET", r"/api/issues", issues), ("GET", r"/api/albums", albums), ("GET", r"/api/keywords", keywords), ("GET", r"/api/photos", photos),
    ("POST", r"/api/links", link), ("DELETE", r"/api/links", unlink), ("POST", r"/api/photos/sync", photos_sync),
]

# ---------------- images ----------------
_lib = None
def lib():
    global _lib
    if _lib is None: _lib = W.photos_lib()
    return _lib
def image_path(uuid, full=False):
    if not re.fullmatch(r"[0-9A-Fa-f-]{36}", uuid): return None
    c = W.db(); r = c.execute("SELECT original_rel FROM photos WHERE uuid=?", (uuid,)).fetchone(); c.close()
    orig = os.path.join(lib(), r[0]) if r and r[0] else None
    if not full:
        tp = W.thumb_path(lib(), uuid, r[0] if r else None)
        if tp: return tp
    if orig and os.path.exists(orig):
        if orig.lower().endswith((".jpg", ".jpeg", ".png")): return orig
        out = os.path.join(CACHE, f"{uuid}{'_full' if full else ''}.jpg")
        if os.path.exists(out): return out
        if shutil.which("sips"):
            subprocess.run(["sips", "-s", "format", "jpeg", *([] if full else ["-Z", "800"]), orig, "--out", out], capture_output=True)
            if os.path.exists(out): return out
    if full: return image_path(uuid, False)
    return None

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        if os.environ.get("WARDROBE_LOG"): super().log_message(fmt, *a)
    def send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(data)
    def route(self, method):
        # Only answer requests addressed to this server by its own name. A page on another site whose domain was re-pointed
        # at 127.0.0.1 (DNS rebinding) sends its own Host and is refused; writes must come from this page (or a non-browser client).
        port = self.server.server_address[1]
        mine = {f"localhost:{port}", f"127.0.0.1:{port}"}
        if (self.headers.get("Host") or "").lower() not in mine: return self.send(421, {"error": "wrong host"})
        if method != "GET":
            origin = self.headers.get("Origin")
            if origin and origin.lower() not in {f"http://{h}" for h in mine}: return self.send(403, {"error": "cross-origin"})
        u = urllib.parse.urlsplit(self.path); path = urllib.parse.unquote(u.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        if method == "GET" and path in ("/", "/index.html"):
            return self.send(200, open(os.path.join(HERE, "static", "index.html"), "rb").read(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})
        m = re.fullmatch(r"/(thumb|photo)/([0-9A-Fa-f-]+)", path)
        if method == "GET" and m:
            try:
                p = image_path(m.group(2), m.group(1) == "photo"); data = open(p, "rb").read() if p else None
            except (PermissionError, OSError, SystemExit): p = data = None
            if not data: return self.send(404, {"error": "no image"})
            return self.send(200, data, "image/jpeg" if not p.lower().endswith(".png") else "image/png", {"Cache-Control": "max-age=86400"})
        for meth, pat, fn in ROUTES:
            mm = re.fullmatch(pat, path)
            if meth == method and mm:
                body = {}
                n = int(self.headers.get("Content-Length") or 0)
                if n: body = json.loads(self.rfile.read(n) or b"{}")
                c = W.db()
                try:
                    res = fn(c, q, body, *mm.groups()); c.commit(); return self.send(200, res)
                except HTTPError as e: c.rollback(); return self.send(e.code, {"error": str(e)})
                except Exception as e: c.rollback(); return self.send(500, {"error": f"{type(e).__name__}: {e}"})
                finally: c.close()
        self.send(404, {"error": "no route"})
    def do_GET(self): self.route("GET")
    def do_POST(self): self.route("POST")
    def do_PATCH(self): self.route("PATCH")
    def do_DELETE(self): self.route("DELETE")

def find_running(port):
    """Return URL of an already-running wardrobe server on/after `port`, else None."""
    import urllib.request
    for pt in range(port, port + 10):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{pt}/api/meta", timeout=0.5) as r:
                if "categories" in json.loads(r.read() or b"{}"): return f"http://localhost:{pt}/"
        except Exception: pass
    return None

if __name__ == "__main__":
    running = find_running(PORT)
    if running:
        print(f"Wardrobe already running → {running}")
        if "--no-browser" not in sys.argv: webbrowser.open(running)
        sys.exit(0)
    W.db().close()                      # create / check / upgrade the catalog before serving (exits if it's newer than this app)
    srv = None
    for pt in range(PORT, PORT + 10):   # skip ports other apps already use
        try: srv = ThreadingHTTPServer(("127.0.0.1", pt), H); break
        except OSError: continue
    if not srv: sys.exit(f"No free port in {PORT}-{PORT+9}; set WARDROBE_PORT")
    url = f"http://localhost:{srv.server_address[1]}/"; print(f"Wardrobe → {url}  (Ctrl-C or close this window to stop)")
    print(f"  data: {W.DATA}")
    probe = os.path.join(HERE, ".sandbox-probe")      # a write outside the data folder should be refused
    try:
        open(probe, "w").close(); os.remove(probe); print("  ⚠ sandbox: OFF — the server can write anywhere you can")
    except OSError: print("  sandbox: on — writes limited to the data folder, network to localhost")
    try:   # record edits made since the last snapshot
        c = W.db(); h = W.backup(c, "snapshot at app start"); c.close()
        if h: print(f"  database snapshot committed: {h}")
    except Exception as e: print(f"  (snapshot skipped: {e})", file=sys.stderr)
    try:
        os.listdir(os.path.join(lib(), "database"))
    except (PermissionError, OSError, SystemExit) as e:
        print("⚠ Can't read the Photos library — thumbnails and Photos sync won't work.\n"
              "  Give the app running this (Terminal) Full Disk Access: System Settings → Privacy & Security → Full Disk Access.", file=sys.stderr)
    if "--no-browser" not in sys.argv:
        try: webbrowser.open(url)
        except Exception: pass
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
