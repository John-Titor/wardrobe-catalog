#!/usr/bin/env python3
"""Wardrobe catalog CLI — stdlib only (Pillow optional, for contact sheets).
Run from anywhere: python3 app/wardrobe.py <command> ...   (data: ../database, or $WARDROBE_DATA)
See STRATEGY.md for the model and workflows."""
import argparse, glob, json, os, shutil, sqlite3, subprocess, sys, tempfile, datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))          # the app (code) folder
DATA = os.path.abspath(os.environ.get("WARDROBE_DATA") or os.path.join(HERE, "..", "database"))   # the data folder
DB = os.path.join(DATA, "wardrobe.db")
DUMP = os.path.join(DATA, "catalog.sql")
# Photos index tables are rebuilt from Photos.app by photos-sync, so dumps keep their schema but not their rows
DUMP_SKIP_ROWS = ("photos", "photo_albums")
CATEGORIES = ["catsuit", "bodysuit", "dress", "top", "bottom", "skirt", "jacket", "corset",
              "gloves", "stockings", "socks", "hood", "mask-kig", "mask-other", "helmet", "headphones",
              "wig", "ears", "collar", "harness", "restraint", "boots", "shoes", "padding", "shaping",
              "underlayer", "accessory", "jewellery", "prop", "bag", "tech", "care", "repair", "other",
              "faceplate", "attachment", "eyes", "case"]
PART_ROLES = ["attachment", "faceplate", "wig", "eyes", "ears", "hair accessory", "lining", "case", "accessory", "other"]
SLOTS = ["base", "underlayer", "shaping", "padding", "dress", "top", "bottom", "outer", "hands", "legs",
         "feet", "head", "face", "wig", "ears", "neck", "accessory", "tech"]
SLOT_ALIASES = {"prop": "accessory"}   # retired slot names → what they became (applied on open and on write)
def norm_slot(x): return SLOT_ALIASES.get(x, x)
PREFIX = {"items": "W", "outfits": "O", "events": "E", "item_groups": "G"}

ITEM_GAPS_VIEW = """CREATE VIEW IF NOT EXISTS item_gaps AS
SELECT id, name, category, status,
  trim(
    (CASE WHEN category IS NULL THEN 'category ' ELSE '' END) ||
    (CASE WHEN maker_id IS NULL AND coalesce(maker_note,'')='' THEN 'maker ' ELSE '' END) ||
    (CASE WHEN colours IS NULL THEN 'colours ' ELSE '' END) ||
    (CASE WHEN material IS NULL THEN 'material ' ELSE '' END) ||
    (CASE WHEN condition IS NULL THEN 'condition ' ELSE '' END) ||
    (CASE WHEN storage_location IS NULL THEN 'storage ' ELSE '' END) ||
    (CASE WHEN weight_g IS NULL THEN 'weight ' ELSE '' END) ||
    (CASE WHEN packed_volume_l IS NULL AND packed_dims_cm IS NULL THEN 'packed_size ' ELSE '' END) ||
    (CASE WHEN fragility IS NULL THEN 'fragility ' ELSE '' END) ||
    (CASE WHEN (SELECT count(*) FROM photo_links p WHERE p.target_type='item' AND p.target_id=items.id)=0 THEN 'photo ' ELSE '' END)
  ) AS missing,
  needs_review
FROM items;"""

# ---------- per-user settings (database/settings.json; optional) ----------
DEFAULT_SETTINGS = {"photos": {"primary_album_prefixes": [], "default_open_folders": []}}
def read_text(path):
    with open(path, encoding="utf-8") as f: return f.read()

def settings():
    """DEFAULT_SETTINGS overlaid with database/settings.json, if present. Personal defaults live there, not in code."""
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        with open(os.path.join(DATA, "settings.json"), encoding="utf-8") as f: user = json.load(f)
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict): out[k].update(v)
            else: out[k] = v
    except FileNotFoundError: pass
    except Exception as e: print(f"warning: ignoring settings.json ({e})", file=sys.stderr)
    return out

# ---------- backups (database repo) ----------
def schema_version(c):
    r = c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() if c.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() else None
    return int(r[0]) if r else 0

def app_commit():
    """Short commit of the app code, '+edits' if the working tree has uncommitted changes to tracked files."""
    try:
        h = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10).stdout.strip()
        if not h: return "uncommitted"
        dirty = subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True, timeout=10).stdout.strip()
        return h + ("+edits" if dirty else "")
    except Exception: return "unknown"

def dump(c, path=None):
    """Write the catalog as SQL text: full schema (exactly as of this schema version) + all rows except the rebuildable Photos index.
    The header records the schema version and the app commit, so any historical dump can be restored with matching code."""
    counts = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("items", "outfits", "outfit_slots", "events", "makers", "photo_links", "item_events", "wears")}
    lines = [f"-- Wardrobe catalog dump",
             f"-- schema_version: {schema_version(c)}",
             f"-- app_commit: {app_commit()}",
             "-- rows: " + " ".join(f"{k}={v}" for k, v in counts.items()),
             "-- not included: rows of " + ", ".join(DUMP_SKIP_ROWS) + " (rebuild with: wardrobe.py photos-sync)",
             "-- restore: python3 app/wardrobe.py restore <this file>  (newer app code upgrades older schemas automatically)", ""]
    skip = tuple(f'INSERT INTO "{t}"' for t in DUMP_SKIP_ROWS)
    lines += [l for l in c.iterdump() if not l.startswith(skip)]
    path = path or DUMP; tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    return counts

def _git(*args, check=True):
    return subprocess.run(["git", "-C", DATA, *args], capture_output=True, text=True, timeout=60, check=check)

def backup(c, message="catalog snapshot", trailer=""):
    """Dump and commit to the database repo (if DATA is a git repo). Tags the first commit at each schema version as schema-vN.
    Returns the new commit hash, or None if nothing changed / no repo."""
    if not os.path.isdir(os.path.join(DATA, ".git")): return None
    dump(c); _git("add", "catalog.sql")
    if _git("diff", "--cached", "--quiet", check=False).returncode == 0: return None
    body = lambda t: t.split("\n\n", 1)[1] if "\n\n" in t else t      # everything after the header block (first blank line)
    prev = _git("show", "HEAD:catalog.sql", check=False)
    if prev.returncode == 0 and body(prev.stdout) == body(read_text(DUMP)):   # only the header moved (e.g. a new app commit)
        _git("reset", "-q", "HEAD", "catalog.sql"); _git("checkout", "-q", "--", "catalog.sql"); return None
    v = schema_version(c)
    _git("commit", "-q", "-m", f"{message}\n\nschema v{v} · app {app_commit()}" + (f"\n\n{trailer}" if trailer else ""))
    if not _git("tag", "-l", f"schema-v{v}").stdout.strip(): _git("tag", f"schema-v{v}")
    return _git("rev-parse", "--short", "HEAD").stdout.strip()

def restore(src, out=None):
    """Build a NEW database from a dump (never touches the live one). Older schemas are upgraded by migrate() on first open."""
    out = out or os.path.join(DATA, f"restored-{dt.datetime.now():%Y%m%d-%H%M%S}.db")
    if os.path.exists(out): raise ValueError(f"{out} already exists")
    r = sqlite3.connect(out); r.execute("PRAGMA journal_mode=PERSIST"); r.executescript(read_text(src))
    # dumps leave out the Photos index; placeholder rows keep photo links valid until `photos-sync` fills them in
    r.execute("INSERT OR IGNORE INTO photos(uuid, kind) SELECT DISTINCT uuid, 'photo' FROM photo_links"); r.commit()
    v = schema_version(r); r.close()
    return out, v

def categories(c):
    """The user's category list: stored in meta (editable), seeded from CATEGORIES, plus any category items use that the list lacks."""
    r = c.execute("SELECT value FROM meta WHERE key='categories'").fetchone()
    cats = json.loads(r[0]) if r else list(CATEGORIES)
    used = [x for (x,) in c.execute("SELECT DISTINCT category FROM items WHERE category IS NOT NULL AND category != ''")]
    return cats + [u for u in used if u not in cats]

def category_renames(c):
    r = c.execute("SELECT value FROM meta WHERE key='category_renames'").fetchone()
    return json.loads(r[0]) if r else {}

def rename_category(c, old, new):
    """Rename `old` to `new` everywhere; if `new` already exists this merges them. Returns items changed."""
    old, new = old.strip(), new.strip()
    if not old or not new or old == new: raise ValueError("give a different new name")
    cats = categories(c)
    if old not in cats: raise ValueError(f"no category '{old}'")
    n = c.execute("UPDATE items SET category=?, updated_at=? WHERE category=?", (new, dt.datetime.now().isoformat(timespec="seconds"), old)).rowcount
    cats = [new if x == old else x for x in cats]; cats = list(dict.fromkeys(cats))
    ren = {k: (new if v == old else v) for k, v in category_renames(c).items()}; ren[old] = new; ren.pop(new, None)
    c.execute("INSERT OR REPLACE INTO meta VALUES('categories', ?)", (json.dumps(cats),))
    c.execute("INSERT OR REPLACE INTO meta VALUES('category_renames', ?)", (json.dumps(ren),))
    return n

def set_categories(c, cats):
    c.execute("INSERT OR REPLACE INTO meta VALUES('categories', ?)", (json.dumps(list(dict.fromkeys(x.strip() for x in cats if x.strip()))),))

def photos_lib():
    """The Photos library: $WARDROBE_PHOTOS_LIB (if set, only that), settings.json photos.library, or the macOS default."""
    env = os.environ.get("WARDROBE_PHOTOS_LIB")
    for p in ([env] if env else [(settings().get("photos") or {}).get("library"), "~/Pictures/Photos Library.photoslibrary"]):
        if p and os.path.isdir(os.path.expanduser(p)): return os.path.expanduser(p)
    raise DomainError("Photos library not found; set WARDROBE_PHOTOS_LIB or photos.library in settings.json")

_MIGRATED = False
ITEM_GROUPS_TABLE = """CREATE TABLE IF NOT EXISTS item_groups (
  id TEXT PRIMARY KEY,            -- G001..
  name TEXT NOT NULL,
  default_item TEXT REFERENCES items(id),  -- the usual pick, if any
  notes TEXT,
  created_at TEXT DEFAULT (datetime('now')))"""
ITEM_REQUIRES_TABLE = """CREATE TABLE IF NOT EXISTS item_requires (
  item_id TEXT NOT NULL REFERENCES items(id),
  requires TEXT NOT NULL,         -- W… (that piece) or G… (any piece of that group)
  note TEXT,
  PRIMARY KEY (item_id, requires))"""
ITEM_GROUP_MEMBERS_TABLE = """CREATE TABLE IF NOT EXISTS item_group_members (
  item_id TEXT NOT NULL REFERENCES items(id),
  group_id TEXT NOT NULL REFERENCES item_groups(id),
  PRIMARY KEY (item_id, group_id))"""
SCHEMA_VERSION = 9

def _migration_steps(c):
    """(version, needed?, statements). Each step is detected by what it adds, applied in one transaction, and stamps its version.
    RULE for new steps: additive only (ADD COLUMN, CREATE TABLE/INDEX/VIEW) — never rename or drop. Append a step, bump SCHEMA_VERSION,
    mirror the change in schema.sql (fresh installs), and handle renamed *values* as data clean-ups (see SLOT_ALIASES)."""
    cl = lambda t: [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
    has = lambda name: bool(c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone())
    return [
        # v2: photo_links.crop = JSON [x,y,w,h] (0-1 fractions of the image)
        (2, lambda: "crop" not in cl("photo_links"), ["ALTER TABLE photo_links ADD COLUMN crop TEXT"]),
        # v3: outfit variants (variant_of; slot overrides base_slot_id/removed), item parts (part_of/part_role), parts fitted in a slot
        (3, lambda: "variant_of" not in cl("outfits"), [
            "ALTER TABLE outfits ADD COLUMN variant_of TEXT REFERENCES outfits(id)",
            "ALTER TABLE outfit_slots ADD COLUMN base_slot_id INTEGER",
            "ALTER TABLE outfit_slots ADD COLUMN removed INTEGER DEFAULT 0",
            "ALTER TABLE outfit_slots ADD COLUMN with_parts TEXT",
            "ALTER TABLE items ADD COLUMN part_of TEXT REFERENCES items(id)",
            "ALTER TABLE items ADD COLUMN part_role TEXT"]),
        # v4: a photo can be in many albums (photos.album is only its primary one, for display)
        (4, lambda: not has("photo_albums"), [
            "CREATE TABLE photo_albums (uuid TEXT NOT NULL, album TEXT NOT NULL, PRIMARY KEY (uuid, album))",
            "CREATE INDEX ix_photo_albums_album ON photo_albums(album)",
            "INSERT OR IGNORE INTO photo_albums SELECT uuid, album FROM photos WHERE album IS NOT NULL"]),
        # v5: items.maker_note — the maker is knowingly unknown / a one-off, so it isn't a missing field
        (5, lambda: "maker_note" not in cl("items"), [
            "ALTER TABLE items ADD COLUMN maker_note TEXT", "DROP VIEW IF EXISTS item_gaps", ITEM_GAPS_VIEW]),
        # v6: interchangeable groups; a slot can name a group; a wear's item list may hold a group id ("one of these")
        (6, lambda: "group_id" not in cl("items"), [
            ITEM_GROUPS_TABLE,
            "ALTER TABLE items ADD COLUMN group_id TEXT REFERENCES item_groups(id)",
            "ALTER TABLE outfit_slots ADD COLUMN group_id TEXT REFERENCES item_groups(id)",
            "ALTER TABLE outfit_slots ADD COLUMN pinned INTEGER DEFAULT 0"]),
        # v7: hard dependencies — wearing a piece always brings these (breast forms / hip pads for an implant suit…)
        (7, lambda: not has("item_requires"), [
            ITEM_REQUIRES_TABLE, "CREATE INDEX IF NOT EXISTS ix_requires_target ON item_requires(requires)"]),
        # v8: which wear created each 'worn' entry (so deleting a wear only takes its own entries), and which outfit a wear
        # lost when that outfit was deleted (so only those are reported, not wears logged without an outfit on purpose)
        (8, lambda: "wear_id" not in cl("item_events"), [
            "ALTER TABLE item_events ADD COLUMN wear_id INTEGER",
            "ALTER TABLE wears ADD COLUMN lost_outfit TEXT",
            """UPDATE item_events SET wear_id = (SELECT w.id FROM wears w WHERE w.outfit_id = item_events.detail
                 AND coalesce(w.date,'') = coalesce(item_events.date,'') AND coalesce(w.event_id,'') = coalesce(item_events.event_id,'')
                 AND ','||coalesce(w.items,'')||',' LIKE '%,'||item_events.item_id||',%' ORDER BY w.id LIMIT 1) WHERE kind='worn'"""]),
        # v9: a piece can be in several interchangeable groups. Membership moves to item_group_members; items.group_id
        # is no longer used (kept, emptied — columns are never dropped)
        (9, lambda: not has("item_group_members"), [
            ITEM_GROUP_MEMBERS_TABLE, "CREATE INDEX IF NOT EXISTS ix_group_members_group ON item_group_members(group_id)",
            "INSERT OR IGNORE INTO item_group_members(item_id, group_id) SELECT id, group_id FROM items WHERE group_id IS NOT NULL",
            "UPDATE items SET group_id=NULL WHERE group_id IS NOT NULL"]),
    ]

def pre_upgrade_copy(c, v):
    """A plain copy of the database before upgrading from schema v`v` (works without git): database/wardrobe-before-v{v}.db."""
    out = os.path.join(DATA, f"wardrobe-before-v{v}.db")
    if os.path.exists(out): out = os.path.join(DATA, f"wardrobe-before-v{v}-{dt.datetime.now():%Y%m%d-%H%M%S}.db")
    d = sqlite3.connect(out); c.backup(d); d.close()
    return out

def migrate(c):
    """In-place schema upgrades: run every step that's still needed, oldest first. Before any change, keep a copy of the
    database (always) and a git snapshot of the dump (if the database folder is a git repo)."""
    steps = [(v, ddl) for v, needed, ddl in _migration_steps(c) if needed()]
    if steps:
        v0 = schema_version(c)
        try: print(f"upgrading the catalog from schema v{v0} to v{steps[-1][0]} — copy kept at {pre_upgrade_copy(c, v0)}", file=sys.stderr)
        except Exception as e: raise RuntimeError(f"Not upgrading: couldn't save a copy of the database first ({e}).")
        try: backup(c, f"snapshot before schema upgrade from v{v0}")
        except Exception as e: print(f"warning: pre-upgrade git snapshot failed: {e}", file=sys.stderr)
    for v, ddl in steps:
        c.execute("BEGIN")                                 # one step = one transaction: all of it or none of it
        try:
            for stmt in ddl: c.execute(stmt)
            c.execute("INSERT OR REPLACE INTO meta VALUES('schema_version',?)", (str(v),))
            c.commit()
        except Exception:
            c.rollback(); raise
    for old, new in SLOT_ALIASES.items():          # data clean-up, not a schema change
        if c.execute("UPDATE outfit_slots SET slot=? WHERE slot=?", (new, old)).rowcount: c.commit()

# ---------- variants & parts ----------
def effective_slots(c, oid, _seen=None):
    """An outfit's pieces after inheritance. Each row is a dict of outfit_slots columns plus:
       origin = own | inherited | override | removed | stale; from_outfit (where an inherited row lives);
       replaces = the base row an override/removal applies to;
       lineage = every row id this piece stands for (the base row, plus overrides of it on the way down). A variant's
       override/removal matches a base piece if its base_slot_id is anywhere in that lineage, so a middle variant
       customising a piece doesn't cut its descendants off. 'stale' = an override/removal whose base piece no longer exists
       (never counted as a piece; reported by Issues). Callers that count usage use live_slots()."""
    _seen = set(_seen or ())
    if oid in _seen: return []                           # cycle guard
    _seen.add(oid)
    o = c.execute("SELECT variant_of FROM outfits WHERE id=?", (oid,)).fetchone()
    own = [dict(r) for r in c.execute("SELECT * FROM outfit_slots WHERE outfit_id=? ORDER BY id", (oid,))]
    if not o or not o[0]:
        return [{**r, "origin": "stale" if r["base_slot_id"] is not None else "own", "lineage": [r["id"]]} for r in own]
    base = effective_slots(c, o[0], _seen)
    out, used = [], set()
    for b in base:
        if b["origin"] in ("removed", "stale"): continue        # removed further up stays removed
        keys = set(b["lineage"])
        cand = [r for r in own if r["id"] not in used and r["base_slot_id"] in keys]
        r = next((x for x in cand if x["base_slot_id"] == b["id"]), None) or (cand[0] if cand else None)
        if r is None: out.append({**b, "origin": "inherited", "from_outfit": b.get("from_outfit") or b["outfit_id"]}); continue
        used.add(r["id"])
        if r["removed"]: out.append({**b, "origin": "removed", "override_id": r["id"], "replaces": b})
        else: out.append({**r, "origin": "override", "replaces": b, "lineage": b["lineage"] + [r["id"]]})
    for r in own:
        if r["id"] in used: continue
        if r["base_slot_id"] is None and not r["removed"]: out.append({**r, "origin": "own", "lineage": [r["id"]]})
        else: out.append({**r, "origin": "stale", "lineage": [r["id"]]})
    return out

def live_slots(c, oid): return [s for s in effective_slots(c, oid) if s["origin"] not in ("removed", "stale")]

def descendants(c, oid):
    out, todo = [], [oid]
    while todo:
        x = todo.pop(0)
        for (v,) in c.execute("SELECT id FROM outfits WHERE variant_of=? ORDER BY id", (x,)).fetchall():
            if v not in out and v != oid: out.append(v); todo.append(v)
    return out

def repair_descendants(c, oid, remap=None):
    """After rows of `oid` changed id or disappeared, keep its variants' overrides/removals pointing at the right pieces.
    `remap` = {old row id: new row id}. An override whose base piece is truly gone becomes an addition (its descendants are
    re-pointed at it); a removal of a gone piece is dropped."""
    for child in [r[0] for r in c.execute("SELECT id FROM outfits WHERE variant_of=? ORDER BY id", (oid,)).fetchall()]:
        rm = dict(remap or {})
        for k, v in rm.items():
            c.execute("UPDATE outfit_slots SET base_slot_id=? WHERE outfit_id=? AND base_slot_id=?", (v, child, k))
        keys = {k for e in effective_slots(c, oid) if e["origin"] not in ("removed", "stale") for k in e["lineage"]}
        for rid, ref, removed in c.execute("SELECT id, base_slot_id, removed FROM outfit_slots WHERE outfit_id=? AND base_slot_id IS NOT NULL", (child,)).fetchall():
            if ref in keys: continue
            if removed: c.execute("DELETE FROM outfit_slots WHERE id=?", (rid,))
            else: c.execute("UPDATE outfit_slots SET base_slot_id=NULL WHERE id=?", (rid,)); rm[ref] = rid
        repair_descendants(c, child, rm)

def delete_slot(c, sid):
    """Delete one slot row and keep variants consistent. Reverting an override re-points descendants at the base piece;
    deleting a real piece turns descendants' swaps of it into additions and drops their removals of it."""
    r = c.execute("SELECT id, outfit_id, base_slot_id FROM outfit_slots WHERE id=?", (sid,)).fetchone()
    if not r: raise ValueError("no such slot")
    c.execute("DELETE FROM outfit_slots WHERE id=?", (sid,))
    repair_descendants(c, r[1], {r[0]: r[2]} if r[2] is not None else None)
    return r[1]

# ---------- interchangeable groups ----------
GONE_STATUS = ("sold", "gifted", "retired", "lost"); GONE_COND = ("retired", "passed on")
def item_gone(r): return r["status"] in GONE_STATUS or (r["condition"] or "") in GONE_COND

def member_ids(c, gid):
    return [r[0] for r in c.execute("SELECT item_id FROM item_group_members WHERE group_id=? ORDER BY CAST(substr(item_id,2) AS INT)", (gid,))]

def groups_of(c, iid):
    """The groups a piece is in: [{id, name, default_item}] by name."""
    return [dict(r) for r in c.execute("""SELECT g.id, g.name, g.default_item FROM item_group_members m JOIN item_groups g ON g.id=m.group_id
                                          WHERE m.item_id=? ORDER BY g.name COLLATE NOCASE""", (iid,))]

def group_members(c, gid):
    """Members of a group, usable ones first (default, then fine, then damaged/lent), each with `available`."""
    g = c.execute("SELECT default_item FROM item_groups WHERE id=?", (gid,)).fetchone()
    dflt = g[0] if g else None
    ms = [dict(r) for r in c.execute("""SELECT i.id,i.name,i.status,i.condition,i.category FROM item_group_members m JOIN items i ON i.id=m.item_id
                                        WHERE m.group_id=? ORDER BY CAST(substr(i.id,2) AS INT)""", (gid,))]
    for m in ms:
        m["available"] = not item_gone(m); m["default"] = m["id"] == dflt
        m["ready"] = m["available"] and m["status"] in ("owned", None) and m["condition"] != "damaged"
    return sorted(ms, key=lambda m: (not m["available"], not m["ready"], not m["default"]))

def group_pick(c, gid, exclude=()):
    """The piece to use for a group slot: its default if usable, else the first usable member; None if none left."""
    for m in group_members(c, gid):
        if m["ready"] and m["id"] not in exclude: return m["id"]
    for m in group_members(c, gid):
        if m["available"] and m["id"] not in exclude: return m["id"]
    return None

def group_outfits(c, gid):
    """Outfits that use a group in a slot, including variants that inherit that slot."""
    return [f"{oid} {name} ({s['slot']})" for oid, name in c.execute("SELECT id, name FROM outfits ORDER BY CAST(substr(id,2) AS INT)").fetchall()
            for s in live_slots(c, oid) if s.get("group_id") == gid and not s.get("item_id")]

def slot_ref(s):
    """What fills a slot: an item id, a group id, or None (gap)."""
    return s.get("item_id") or s.get("group_id")

# ---------- requirements (hard dependencies) ----------
def requires_of(c, iid):
    return [dict(r) for r in c.execute("SELECT requires, note FROM item_requires WHERE item_id=? ORDER BY requires", (iid,))]

def expand_requires(c, iid, _seen=None):
    """Everything wearing `iid` brings along, transitively: [{ref, via, piece}] where ref is W…/G…, via = the piece that
       requires it, piece = the item that would actually be packed (ref itself, or the group's pick; None = none left).
       Each piece appears once, even if several pieces require it; loops are cut."""
    seen = _seen if _seen is not None else {iid}; out = []
    for r in requires_of(c, iid):
        ref = r["requires"]
        if ref in seen: continue
        seen.add(ref)
        piece = group_pick(c, ref) if ref.startswith("G") else ref
        out.append({"ref": ref, "via": iid, "note": r["note"], "piece": piece})
        if piece and (piece == ref or piece not in seen):       # follow the piece's own requirements too
            seen.add(piece); out += expand_requires(c, piece, seen)
    return out

def slot_piece(c, s):
    """The item a slot would actually use: its item, or its group's pick."""
    return s.get("item_id") or (group_pick(c, s["group_id"]) if s.get("group_id") else None)

def requires_cycle(c, iid, ref):
    """Would `iid requires ref` create a loop (ref — or a member of group ref — already needs iid)?"""
    starts = [ref] if ref.startswith("W") else member_ids(c, ref)
    if iid in starts: return True
    todo, seen = list(starts), set()
    while todo:
        x = todo.pop()
        if x in seen: continue
        seen.add(x)
        for (t,) in c.execute("SELECT requires FROM item_requires WHERE item_id=?", (x,)).fetchall():
            if t == iid: return True
            if t.startswith("G"):
                ms = member_ids(c, t)
                if iid in ms: return True
                todo += ms
            else: todo.append(t)
    return False

def outfit_uses(c):
    """{item_id: [{outfit_id, outfit_name, slot, use}]} where use = primary | backup | part, across all outfits incl. inherited pieces."""
    uses = {}
    for oid, name, status in c.execute("SELECT id, name, status FROM outfits").fetchall():
        for s in live_slots(c, oid):
            def add(i, use):
                if i: uses.setdefault(i, []).append({"outfit_id": oid, "outfit_name": name, "outfit_status": status, "slot": s["slot"], "use": use,
                                                     "inherited": s["origin"] == "inherited"})
            add(s["item_id"], "primary")
            if s.get("group_id"):
                for m in member_ids(c, s["group_id"]): add(m, "group")
            for x in (s["alternates"] or "").split(","): add(x.strip(), "backup")
            for x in (s["with_parts"] or "").split(","): add(x.strip(), "part")
            p = slot_piece(c, s)
            for q in expand_requires(c, p) if p else []:
                if q["ref"].startswith("G"):
                    for m in member_ids(c, q["ref"]): add(m, "required")
                else: add(q["ref"], "required")
    return uses

def outfit_ancestors(c, oid):
    seen = []
    while oid and oid not in seen:
        seen.append(oid); r = c.execute("SELECT variant_of FROM outfits WHERE id=?", (oid,)).fetchone(); oid = r[0] if r else None
    return seen[1:]

def item_ancestors(c, iid):
    seen = []
    while iid and iid not in seen:
        seen.append(iid); r = c.execute("SELECT part_of FROM items WHERE id=?", (iid,)).fetchone(); iid = r[0] if r else None
    return seen[1:]

def attach_variant(c, oid, base):
    """Make standalone outfit `oid` a variant of `base`, keeping only its differences:
       same slot + same item as a base piece → inherited; same slot, different item → swap; base pieces it lacks → removed; the rest → additions.
       Rows of `oid` keep their ids where they survive; `oid`'s own variants are re-pointed (repair_descendants)."""
    own = [dict(r) for r in c.execute("SELECT * FROM outfit_slots WHERE outfit_id=? ORDER BY id", (oid,))]
    base_rows = live_slots(c, base); used = set(); remap = {}
    c.execute("UPDATE outfits SET variant_of=? WHERE id=?", (base, oid))
    for r in own:
        same = next((b for b in base_rows if b["id"] not in used and b["slot"] == r["slot"] and b["item_id"] == r["item_id"] and b.get("group_id") == r.get("group_id") and b["want"] == r["want"]), None)
        if same:
            used.add(same["id"])
            if (r["alternates"], r["with_parts"], r["notes"], r["required"], r.get("pinned")) == (same["alternates"], same["with_parts"], same["notes"], same["required"], same.get("pinned")):
                c.execute("DELETE FROM outfit_slots WHERE id=?", (r["id"],)); remap[r["id"]] = same["id"]; continue
            c.execute("UPDATE outfit_slots SET base_slot_id=? WHERE id=?", (same["id"], r["id"])); continue
        swap = next((b for b in base_rows if b["id"] not in used and b["slot"] == r["slot"]), None)
        if swap: used.add(swap["id"]); c.execute("UPDATE outfit_slots SET base_slot_id=? WHERE id=?", (swap["id"], r["id"]))
    for b in base_rows:
        if b["id"] not in used:
            c.execute("INSERT INTO outfit_slots(outfit_id,slot,base_slot_id,removed) VALUES(?,?,?,1)", (oid, b["slot"], b["id"]))
    repair_descendants(c, oid, remap)

ISSUE_KINDS = {   # kind: (severity, heading, explanation)
    "gone-item":      ("problem", "Outfits using pieces you no longer have", "A piece in the outfit is retired, sold, gifted, lost or passed on."),
    "gone-backup":    ("warning", "Backups you no longer have", "A slot lists a retired / passed-on item as its backup."),
    "damaged-item":   ("warning", "Damaged pieces in outfits", "Repair before wearing, or swap in a backup."),
    "lent-item":      ("info",    "Pieces out on loan", "In an outfit but currently lent out."),
    "group-empty":    ("problem", "Group slots with no piece left", "Every piece in the interchangeable group is retired, sold, gifted, lost or passed on."),
    "group-default-gone": ("warning", "Group defaults you no longer have", "The group's usual pick is gone — choose another default or clear it."),
    "gone-required":  ("problem", "Required pieces you no longer have", "A piece in the outfit requires another (e.g. a suit's breast forms or hip pads) that is gone, or a required group with nothing left."),
    "gap-in-complete":("problem", "'Complete' outfits with a required gap", "Either fill the gap or mark the outfit partial."),
    "empty-outfit":   ("warning", "Outfits with no pieces", "Nothing in it yet."),
    "dup-item":       ("warning", "Same item in two slots of one outfit", "Often left over from a merge — usually one slot should go."),
    "stale-part":     ("warning", "Fitted parts that don't belong to the slot's item", "The part was detached from that item, or the item was swapped."),
    "gone-part":      ("problem", "Fitted parts you no longer have", "A faceplate / attachment fitted for this look is lost, retired or passed on — retire this variation or fit another part."),
    "unknown-maker":  ("warning", "Items with an unknown maker", "The maker record was deleted or mistyped."),
    "missing-parent": ("problem", "Broken links", "A variant's base outfit, or a part's parent item, no longer exists."),
    "group-candidate":("info",    "Pieces that could be a group slot", "This slot names one piece of an interchangeable group. Use the group (any of them will do), or keep this specific piece."),
    "stale-override": ("warning", "Variant changes that lost their base piece", "A variant swaps or removes a piece its base outfit no longer has. It isn't counted as a piece; keep it as an addition, or delete it."),
    "orphan-wear":    ("warning", "Wears whose outfit was deleted", "A logged wear no longer points at an outfit (or at an event that still exists). Attach it to an outfit, or delete it."),
    "review":         ("info",    "Records still flagged for review", "Machine-seeded guesses waiting for your confirmation."),
}

def find_issues(c):
    """Everything worth fixing, variant-aware. A problem on an inherited piece is reported once, on the outfit that owns
       the row, with `affects` listing the variants that inherit it."""
    items = {r["id"]: dict(r) for r in c.execute("SELECT id,name,status,condition,part_of,maker_id,needs_review FROM items")}
    member_of = {}; members = {}
    for iid_, gid_ in c.execute("SELECT item_id, group_id FROM item_group_members"):
        member_of.setdefault(iid_, []).append(gid_); members.setdefault(gid_, []).append(iid_)
    groups = {r["id"]: dict(r) for r in c.execute("SELECT id,name,default_item FROM item_groups")}
    gone = lambda i: i in items and (items[i]["status"] in GONE_STATUS or (items[i]["condition"] or "") in GONE_COND)
    why = lambda i: items[i]["condition"] if (items[i]["condition"] or "") in GONE_COND else items[i]["status"]
    outfits = {r["id"]: dict(r) for r in c.execute("SELECT id,name,status,variant_of,needs_review FROM outfits")}
    out = []; inherit_from = {}
    def add(kind, **k): out.append({"kind": kind, "severity": ISSUE_KINDS[kind][0], **k})
    active = lambda oid: outfits[oid]["status"] != "retired"
    LIVE = {oid: live_slots(c, oid) for oid in outfits}
    for oid, live in LIVE.items():                   # who inherits which row (active outfits only)
        if active(oid):
            for s in live:
                if s["origin"] == "inherited": inherit_from.setdefault(s["id"], []).append(oid)
    for oid, o in outfits.items():
        live = LIVE[oid]
        if not active(oid):
            # retired outfits aren't expected to be wearable — but rows that active variants still inherit are checked here
            live = [s for s in live if s["origin"] != "inherited" and inherit_from.get(s["id"])]
            if not live: continue
        elif not live: add("empty-outfit", outfit_id=oid, text=f"{o['name']} has no pieces")
        seen = {}
        for s in live:
            if s["item_id"] and active(oid): seen.setdefault(s["item_id"], []).append((s["slot"], s["id"], s["origin"]))
            if s["origin"] == "inherited": continue    # reported where the row lives
            base = dict(outfit_id=oid, slot_id=s["id"], slot=s["slot"], origin=s["origin"], outfit_retired=not active(oid))
            i = s["item_id"]
            if i and gone(i): add("gone-item", item_id=i, alternates=s["alternates"], text=f"{s['slot']}: {i} {items[i]['name']} is {why(i)}", **base)
            elif i and items.get(i, {}).get("condition") == "damaged": add("damaged-item", item_id=i, text=f"{s['slot']}: {i} {items[i]['name']} is damaged", **base)
            elif i and items.get(i, {}).get("status") == "lent": add("lent-item", item_id=i, text=f"{s['slot']}: {i} {items[i]['name']} is lent out", **base)
            gid = s.get("group_id")
            if gid and not i:
                gname = groups.get(gid, {}).get("name", "(deleted group)")
                if gid not in groups or not any(not gone(m) for m in members.get(gid, [])):
                    add("group-empty", group_id=gid, text=f"{s['slot']}: no piece left in group {gid} {gname}", **base)
            gs = sorted((groups[g] for g in member_of.get(i, []) if g in groups), key=lambda g: g["name"].lower()) if i else []
            if gs and not s.get("pinned") and active(oid) and not gone(i):
                add("group-candidate", item_id=i, group_id=gs[0]["id"], group_ids=[g["id"] for g in gs],
                    text=f"{s['slot']}: {i} {items[i]['name']} is in " + ", ".join(f"{g['id']} {g['name']}" for g in gs), **base)
            p = i or (group_pick(c, gid) if gid else None)
            for q in expand_requires(c, p) if p and active(oid) else []:
                ref = q["ref"]
                bad = (q["piece"] is None) if ref.startswith("G") else (ref not in items or gone(ref))
                if bad:
                    what = f"any of {ref} {groups.get(ref, {}).get('name', '(deleted group)')} — none left" if ref.startswith("G") else f"{ref} {items.get(ref, {}).get('name', '(deleted)')} is {why(ref) if ref in items else 'deleted'}"
                    add("gone-required", item_id=q["via"], required=ref, text=f"{s['slot']}: {q['via']} {items.get(q['via'], {}).get('name', '')} requires {what}", **base)
            for b in [x for x in (s["alternates"] or "").split(",") if x]:
                if b not in items or gone(b): add("gone-backup", item_id=b, text=f"{s['slot']}: backup {b} {items.get(b, {}).get('name', '(deleted)')} is {why(b) if b in items else 'deleted'}", **base)
            for pt in [x for x in (s["with_parts"] or "").split(",") if x]:
                if pt in items and gone(pt): add("gone-part", item_id=pt, text=f"{s['slot']}: fitted part {pt} {items[pt]['name']} is {why(pt)}", **base)
                elif pt not in items or items[pt]["part_of"] != i: add("stale-part", item_id=pt, text=f"{s['slot']}: fitted part {pt} {items.get(pt, {}).get('name', '(deleted)')} isn't a part of {i or 'this slot'}", **base)
            if o["status"] == "complete" and active(oid) and i is None and not s.get("group_id") and s["required"]: add("gap-in-complete", text=f"{s['slot']}: gap — {s['want'] or '?'}", **base)
        for i, slots in seen.items():
            if len(slots) > 1: add("dup-item", outfit_id=oid, item_id=i, slots=[{"slot": a, "slot_id": b, "origin": o_} for a, b, o_ in slots],
                                   text=f"{i} {items.get(i, {}).get('name', '')} is in {', '.join(a for a, _, _ in slots)}")
        if not active(oid): continue
        if o["variant_of"] and o["variant_of"] not in outfits: add("missing-parent", outfit_id=oid, text=f"{o['name']} is a variant of missing outfit {o['variant_of']}")
        if oid in outfit_ancestors(c, oid): add("missing-parent", outfit_id=oid, text=f"{o['name']} is part of a variant loop")
    for iid, it in items.items():
        if it["part_of"] and it["part_of"] not in items: add("missing-parent", item_id=iid, text=f"{it['name']} is a part of missing item {it['part_of']}")
        if it["maker_id"] and not c.execute("SELECT 1 FROM makers WHERE id=?", (it["maker_id"],)).fetchone(): add("unknown-maker", item_id=iid, text=f"{it['name']}: maker '{it['maker_id']}'")
    for gid, g in groups.items():
        d = g["default_item"]
        if d and (d not in items or gone(d) or gid not in member_of.get(d, [])):
            add("group-default-gone", group_id=gid, item_id=d if d in items else None,
                text=f"{gid} {g['name']}: default {d} {items.get(d, {}).get('name', '(deleted)')} is " + (why(d) if d in items and gone(d) else "no longer in the group"))
    for oid, o in outfits.items():
        if not active(oid): continue
        for e in effective_slots(c, oid):
            if e["origin"] == "stale":
                what = "removal of a" if e["removed"] else (f"swap to {e['item_id']} {items.get(e['item_id'], {}).get('name', '')}" if e["item_id"] else "swap")
                add("stale-override", outfit_id=oid, slot_id=e["id"], slot=e["slot"], removed=bool(e["removed"]), origin="stale",
                    text=f"{e['slot']}: {what} piece the base no longer has")
    evs = {r[0]: r[1] for r in c.execute("SELECT id, name FROM events")}
    for w in c.execute("SELECT id, outfit_id, event_id, date, items, worked, failed, lost_outfit FROM wears").fetchall():
        lost_o = (not w["outfit_id"] and w["lost_outfit"]) or (w["outfit_id"] and w["outfit_id"] not in outfits)
        lost_e = w["event_id"] and w["event_id"] not in evs
        if lost_o or lost_e:
            where = (f"{w['event_id']} {evs.get(w['event_id'], '(deleted event)')}" if w["event_id"] else "no event")
            why_ = (f"its outfit {w['lost_outfit'] or w['outfit_id']} was deleted") if lost_o else "its event was deleted"
            add("orphan-wear", wear_id=w["id"], event_id=w["event_id"] if not lost_e else None,
                text=f"{w['date'] or '?'} · {where} — {why_}" + (f" · pieces: {w['items']}" if w["items"] else "") +
                     (f" · worked: {w['worked']}" if w["worked"] else "") + (f" · failed: {w['failed']}" if w["failed"] else ""))
    for x in out:
        if x.get("slot_id"): x["affects"] = [v for v in inherit_from.get(x["slot_id"], []) if v != x["outfit_id"]]
    n_rev_i = sum(1 for it in items.values() if it["needs_review"] and it["status"] not in GONE_STATUS)
    n_rev_o = sum(1 for o in outfits.values() if o["needs_review"])
    if n_rev_i or n_rev_o: add("review", text=f"{n_rev_i} items and {n_rev_o} outfits", n_items=n_rev_i, n_outfits=n_rev_o)
    order = {"problem": 0, "warning": 1, "info": 2}
    return sorted(out, key=lambda x: (order[x["severity"]], list(ISSUE_KINDS).index(x["kind"])))

def detach_variant(c, oid):
    """Turn a variant into a standalone outfit with the same pieces. Own rows and overrides keep their ids (overrides just
    lose their link), inherited pieces are copied in, removals go; `oid`'s own variants are re-pointed at the new rows."""
    eff = effective_slots(c, oid); remap = {}
    if not c.execute("SELECT variant_of FROM outfits WHERE id=?", (oid,)).fetchone()[0]: return
    for e in eff:
        if e["origin"] == "own": new = e["id"]
        elif e["origin"] == "override":
            c.execute("UPDATE outfit_slots SET base_slot_id=NULL WHERE id=?", (e["id"],)); new = e["id"]
        elif e["origin"] == "inherited":
            new = c.execute("INSERT INTO outfit_slots(outfit_id,slot,item_id,want,required,alternates,notes,with_parts,group_id,pinned) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (oid, e["slot"], e["item_id"], e["want"], e["required"], e["alternates"], e["notes"], e["with_parts"], e.get("group_id"), e.get("pinned") or 0)).lastrowid
        elif e["origin"] == "removed": c.execute("DELETE FROM outfit_slots WHERE id=?", (e["override_id"],)); continue
        else: continue                                         # stale rows stay (and stay reported)
        for k in e["lineage"]: remap[k] = new
    c.execute("UPDATE outfits SET variant_of=NULL WHERE id=?", (oid,))
    repair_descendants(c, oid, remap)

def db():
    global _MIGRATED
    os.makedirs(DATA, exist_ok=True)
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
    # PERSIST: never delete the journal file (deletes are blocked in some sandboxes; harmless on macOS)
    c.execute("PRAGMA journal_mode=PERSIST"); c.execute("PRAGMA foreign_keys=ON")
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='items'").fetchone():
        init_schema(c)                                     # new install: create the current schema
    v = int(schema_version(c) or 0)
    if v > SCHEMA_VERSION:
        c.close()
        raise SchemaTooNew(f"This catalog uses schema v{v}, but this copy of the app only understands up to v{SCHEMA_VERSION}.\n"
                 f"Update the app (e.g. `git pull` in {HERE}) and try again. Nothing was changed.")
    if not _MIGRATED: migrate(c); _MIGRATED = True
    return c

def init_schema(c):
    c.executescript(read_text(os.path.join(HERE, "schema.sql")))
    c.execute("INSERT OR REPLACE INTO meta VALUES('schema_version',?)", (str(SCHEMA_VERSION),)); c.commit()

def next_id(c, table):
    """Next W/O/E/G id. Never reuses one: a per-prefix high-water mark in meta ('last_id_W' …) remembers the highest id
    ever issued, so deleting the newest record doesn't hand its id (and any wear lists / labels naming it) to a new one."""
    p = PREFIX[table]
    r = c.execute(f"SELECT max(CAST(substr(id,2) AS INT)) FROM {table} WHERE id LIKE ?", (p + "%",)).fetchone()
    hw = c.execute("SELECT value FROM meta WHERE key=?", (f"last_id_{p}",)).fetchone()
    n = max(r[0] or 0, int(hw[0]) if hw else 0) + 1
    c.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (f"last_id_{p}", str(n)))
    return f"{p}{n:03d}"

def cols(c, table): return [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
def table_for(i):
    """W001/O001/E001/G001 → its table; anything else (e.g. a maker slug like 'wyu') → makers."""
    import re as _re
    return {"W": "items", "O": "outfits", "E": "events", "G": "item_groups"}[i[0].upper()] if _re.fullmatch(r"[WOEGwoeg]\d+", i or "") else "makers"

def apply_fields(c, table, rid, pairs):
    """pairs: ['field=value', 'attrs.key=value', ...]; empty value -> NULL"""
    valid = cols(c, table); sets = {}; attrs = None
    for kv in pairs:
        k, _, v = kv.partition("=")
        v = None if v == "" else v
        if k.startswith("attrs."):
            if attrs is None:
                if "attrs" in sets: attrs = json.loads(sets.pop("attrs") or "{}")     # attrs={…} given earlier in this command
                else:
                    row = c.execute(f"SELECT attrs FROM {table} WHERE id=?", (rid,)).fetchone()
                    try: attrs = json.loads(row[0]) if row and row[0] else {}
                    except ValueError: attrs = {}
            attrs[k[6:]] = v
        elif table == "outfits" and k == "variant_of": set_variant_of(c, rid, v)
        elif table == "items" and k == "part_of": set_part_of(c, rid, v)
        elif table == "items" and k in ("group_id", "groups"):
            set_groups(c, rid, [g.strip().upper() for g in (v or "").split(",") if g.strip()])   # groups=G001,G003 (empty = none)
        elif table == "item_groups" and k == "default_item": set_group_default(c, rid, v)
        elif k == "attrs": sets[k] = check_attrs(v)
        elif k in valid and k not in ("id", "created_at"):
            sets[k] = v
        else: sys.exit(f"unknown field '{k}' for {table}. Valid: {', '.join(valid)}")
    if attrs is not None: sets["attrs"] = json.dumps(attrs, ensure_ascii=False)
    if table == "items" and sets.get("category") and sets["category"] not in categories(c):
        print(f"note: category '{sets['category']}' is new — added to the category list", file=sys.stderr)
        set_categories(c, categories(c) + [sets["category"]])
    if "updated_at" in valid: sets["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    if sets:
        c.execute(f"UPDATE {table} SET {', '.join(k+'=?' for k in sets)} WHERE id=?", (*sets.values(), rid))

# ---------- domain operations (shared by the CLI and the API — one set of rules) ----------
class SchemaTooNew(RuntimeError):
    """The catalog was written by a newer app. Nothing was changed; update the app."""

class DomainError(ValueError):
    """A request the catalog's rules refuse (bad reference, loop, invalid value). The API answers 400, the CLI exits with the message."""

def _exists(c, table, rid): return bool(rid) and bool(c.execute(f"SELECT 1 FROM {table} WHERE id=?", (rid,)).fetchone())

def check_attrs(v):
    """attrs must be a JSON object (or empty). Returns the JSON text to store, or None."""
    if v in (None, "", {}): return None
    if isinstance(v, str):
        try: v = json.loads(v)
        except ValueError: raise DomainError("attrs must be a JSON object, e.g. {\"eyes\": \"blue\"} (or use attrs.key=value)")
    if not isinstance(v, dict): raise DomainError("attrs must be a JSON object")
    v = {a: b for a, b in v.items() if b not in (None, "")}
    return json.dumps(v, ensure_ascii=False) if v else None

def log_event(c, iid, kind, date=None, detail=None, event_id=None):
    """Append to an item's history, with the status/condition side effects of that kind of event."""
    if not _exists(c, "items", iid): raise DomainError("no such item " + str(iid))
    if not kind: raise DomainError("kind required")
    date = date or dt.date.today().isoformat(); event_id = event_id or None
    if event_id and not _exists(c, "events", event_id): raise DomainError("no such event " + event_id)
    if kind == "worn":
        if not log_worn(c, iid, date, event_id, detail or None):
            raise DomainError("already logged as worn on that date" + (" at that event" if event_id else ""))
        return
    c.execute("INSERT INTO item_events(item_id,date,kind,detail,event_id) VALUES(?,?,?,?,?)", (iid, date, kind, detail or None, event_id))
    if kind in ("sold", "gifted", "retired", "lost", "lent"): c.execute("UPDATE items SET status=? WHERE id=?", (kind, iid))
    if kind in ("sold", "gifted"): c.execute("UPDATE items SET condition='passed on' WHERE id=?", (iid,))
    if kind == "retired": c.execute("UPDATE items SET condition='retired' WHERE id=?", (iid,))
    if kind in ("returned", "received", "acquired"): c.execute("UPDATE items SET status='owned' WHERE id=?", (iid,))
    if kind in ("damaged", "repaired"): c.execute("UPDATE items SET condition=? WHERE id=?", (kind, iid))

def create_outfit(c, name, status=None):
    i = next_id(c, "outfits"); c.execute("INSERT INTO outfits(id,name,status) VALUES(?,?,?)", (i, name or "New outfit", status or "concept")); return i

def create_variant(c, base, name=None, status=None):
    b = c.execute("SELECT * FROM outfits WHERE id=?", (base,)).fetchone()
    if not b: raise DomainError("no such outfit " + str(base))
    i = next_id(c, "outfits")
    c.execute("INSERT INTO outfits(id,name,status,variant_of,character,tags,fit_config) VALUES(?,?,?,?,?,?,?)",
              (i, name or b["name"] + " — variant", status or "concept", base, b["character"], b["tags"], b["fit_config"]))
    return i

def set_variant_of(c, oid, base):
    """Make `oid` a variant of `base` keeping only its differences (or standalone with base=None), without losing what it looks like."""
    if base:
        if base == oid or oid in outfit_ancestors(c, base): raise DomainError("an outfit can't be a variant of itself or of its own variants")
        if not _exists(c, "outfits", base): raise DomainError("no such outfit " + base)
        detach_variant(c, oid); attach_variant(c, oid, base)
    else: detach_variant(c, oid)

def set_part_of(c, iid, parent):
    if parent:
        if parent == iid or iid in item_ancestors(c, parent): raise DomainError("an item can't be a part of itself or of one of its own parts")
        if not _exists(c, "items", parent): raise DomainError("no such item " + parent)
    c.execute("UPDATE items SET part_of=? WHERE id=?", (parent or None, iid))

def add_to_group(c, iid, gid):
    """Add a piece to a group (it keeps its other groups)."""
    if not _exists(c, "items", iid): raise DomainError("no such item " + str(iid))
    if not _exists(c, "item_groups", gid): raise DomainError("no such group " + str(gid))
    c.execute("INSERT OR IGNORE INTO item_group_members(item_id, group_id) VALUES(?,?)", (iid, gid))

def remove_from_group(c, iid, gid=None):
    """Take a piece out of one group (or all of them with gid=None); it stops being those groups' default."""
    if gid:
        c.execute("DELETE FROM item_group_members WHERE item_id=? AND group_id=?", (iid, gid))
        c.execute("UPDATE item_groups SET default_item=NULL WHERE id=? AND default_item=?", (gid, iid))
    else:
        c.execute("DELETE FROM item_group_members WHERE item_id=?", (iid,))
        c.execute("UPDATE item_groups SET default_item=NULL WHERE default_item=?", (iid,))

def set_groups(c, iid, gids):
    """Make a piece's groups exactly `gids`."""
    want = set(gids or ()); have = {g["id"] for g in groups_of(c, iid)}
    for g in have - want: remove_from_group(c, iid, g)
    for g in sorted(want - have): add_to_group(c, iid, g)

def set_group_default(c, gid, iid):
    if iid and not c.execute("SELECT 1 FROM item_group_members WHERE item_id=? AND group_id=?", (iid, gid)).fetchone(): raise DomainError(f"{iid} isn't in {gid}")
    c.execute("UPDATE item_groups SET default_item=? WHERE id=?", (iid or None, gid))

SLOT_FIELDS = ("slot", "item_id", "group_id", "want", "required", "alternates", "notes", "with_parts", "pinned", "base_slot_id")
def slot_values(patch):
    """Normalise a slot change: a G… in item_id means the group; a group slot names no specific piece (no parts, not pinned);
    old slot names map to current ones; only real slot fields; base_slot_id may only be cleared ('keep as addition')."""
    b = {k: (None if isinstance(v, str) and v.strip() == "" else v) for k, v in patch.items()}
    bad = [k for k in b if k not in SLOT_FIELDS]
    if bad: raise DomainError("bad slot field " + ", ".join(bad))
    if b.get("base_slot_id") is not None: raise DomainError("base_slot_id can only be cleared here")
    if str(b.get("item_id") or "").upper().startswith("G"): b["group_id"], b["item_id"] = b["item_id"].upper(), None
    if b.get("group_id"): b.update(item_id=None, with_parts=None, pinned=0)
    elif b.get("item_id"): b["group_id"] = None
    if b.get("slot"): b["slot"] = norm_slot(b["slot"])
    for k in ("required", "pinned"):
        if isinstance(b.get(k), bool): b[k] = int(b[k])
    return b

def update_slot(c, sid, patch):
    r = c.execute("SELECT outfit_id FROM outfit_slots WHERE id=?", (sid,)).fetchone()
    if not r: raise DomainError("no such slot")
    b = slot_values(patch)
    if b.get("item_id") and not _exists(c, "items", b["item_id"]): raise DomainError("no such item " + b["item_id"])
    if b.get("group_id") and not _exists(c, "item_groups", b["group_id"]): raise DomainError("no such group " + b["group_id"])
    if b: c.execute(f"UPDATE outfit_slots SET {', '.join(k + '=?' for k in b)} WHERE id=?", (*b.values(), sid))
    return r[0]

def delete_item(c, iid):
    """Delete an item and every reference to it: slots it fills become gaps naming it; parts, group defaults, requirements,
    backups, fitted parts, photo links and history go."""
    r = c.execute("SELECT name FROM items WHERE id=?", (iid,)).fetchone()
    if not r: raise DomainError("no such item " + str(iid))
    c.execute("UPDATE outfit_slots SET want=coalesce(want, ?), item_id=NULL WHERE item_id=?", (f"(deleted {iid}) {r[0]}", iid))
    c.execute("UPDATE items SET part_of=NULL WHERE part_of=?", (iid,))
    c.execute("UPDATE item_groups SET default_item=NULL WHERE default_item=?", (iid,))
    c.execute("DELETE FROM item_requires WHERE item_id=? OR requires=?", (iid, iid))
    c.execute("DELETE FROM item_group_members WHERE item_id=?", (iid,))
    for col in ("alternates", "with_parts"):
        for sid, v in c.execute(f"SELECT id, {col} FROM outfit_slots WHERE ','||coalesce({col},'')||',' LIKE ?", (f"%,{iid},%",)).fetchall():
            c.execute(f"UPDATE outfit_slots SET {col}=? WHERE id=?", (",".join(x for x in v.split(",") if x and x != iid) or None, sid))
    for t, col in (("photo_links", "target_id"), ("item_events", "item_id")): c.execute(f"DELETE FROM {t} WHERE {col}=?", (iid,))
    c.execute("DELETE FROM items WHERE id=?", (iid,))

# ---------- commands ----------
def cmd_init(a):
    c = db(); print("ok", DB, f"(schema v{schema_version(c)})")   # db() creates the schema in a new database

def cmd_add(a):
    c = db(); out = []
    for name in a.names:
        i = next_id(c, "items")
        c.execute("INSERT INTO items(id,name,needs_review) VALUES(?,?,?)", (i, name, 1 if a.review else 0))
        apply_fields(c, "items", i, a.set or [])
        out.append(i); print(i, name)
    c.commit()

def cmd_set(a):
    c = db(); t = table_for(a.id)
    if not c.execute(f"SELECT 1 FROM {t} WHERE id=?", (a.id,)).fetchone(): sys.exit("no such id")
    apply_fields(c, t, a.id, a.fields); c.commit(); print("ok")

def row_dict(r): return {k: r[k] for k in r.keys() if r[k] is not None}

def cmd_show(a):
    c = db(); t = table_for(a.id); r = c.execute(f"SELECT * FROM {t} WHERE id=?", (a.id,)).fetchone()
    if not r: sys.exit("no such id")
    d = row_dict(r)
    if t == "items":
        d["missing"] = c.execute("SELECT missing FROM item_gaps WHERE id=?", (a.id,)).fetchone()[0]
        d["outfits"] = [f"{u['outfit_id']} {u['outfit_name']} ({u['slot']}, {u['use']}{', inherited' if u['inherited'] else ''})" for u in outfit_uses(c).get(a.id, [])]
        d["parts"] = [f"{x[0]} {x[1]} ({x[2] or 'part'})" for x in c.execute("SELECT id,name,part_role FROM items WHERE part_of=?", (a.id,))]
        nm0 = lambda r: (c.execute("SELECT name FROM item_groups WHERE id=?", (r,)) if r.startswith("G") else c.execute("SELECT name FROM items WHERE id=?", (r,))).fetchone()
        d["requires"] = [f"{q['ref']} {(nm0(q['ref']) or [''])[0]}" + (f" (via {q['via']})" if q["via"] != a.id else "") + ("" if q["piece"] else " — NONE LEFT") for q in expand_requires(c, a.id)]
        d["required_by"] = [f"{x[0]} {x[1]}" for x in c.execute("SELECT i.id, i.name FROM item_requires r JOIN items i ON i.id=r.item_id WHERE r.requires=? OR r.requires IN (SELECT group_id FROM item_group_members WHERE item_id=?)", (a.id, a.id))]
        d["groups"] = [f"{g['id']} {g['name']}" + (" (default)" if g["default_item"] == a.id else "") for g in groups_of(c, a.id)]
        d["history"] = [f"{x['date'] or '?'} {x['kind']} {x['detail'] or ''}".strip() for x in c.execute("SELECT * FROM item_events WHERE item_id=? ORDER BY date", (a.id,))]
    if t == "item_groups":
        d["members"] = [f"{m['id']} {m['name']}" + (" (default)" if m["default"] else "") + ("" if m["available"] else f" [{m['condition'] if (m['condition'] or '') in GONE_COND else m['status']}]")
                        for m in group_members(c, a.id)]
        d["outfits"] = group_outfits(c, a.id)
    if t == "outfits":
        nm = lambda i: (c.execute("SELECT name FROM items WHERE id=?", (i,)).fetchone() or [""])[0]
        gn = lambda g: (c.execute("SELECT name FROM item_groups WHERE id=?", (g,)).fetchone() or [""])[0]
        d["slots"] = [f"{s['slot']}: " + (f"{s['item_id']} {nm(s['item_id'])}" if s['item_id'] else f"any of {s['group_id']} {gn(s['group_id'])} (pick: {group_pick(c, s['group_id']) or 'none left'})" if s.get('group_id') else f"GAP — {s['want']}") +
                      ("" if s['required'] else " (optional)") + (f" alt:{s['alternates']}" if s['alternates'] else "") +
                      (f" parts:{s['with_parts']}" if s['with_parts'] else "") +
                      ("".join(f" +requires:{q['ref']}" for q in expand_requires(c, slot_piece(c, s))) if slot_piece(c, s) else "") + (f" — {s['notes']}" if s['notes'] else "") +
                      ({"inherited": f"  [from {s.get('from_outfit')}]", "override": "  [swapped in this variant]", "removed": "  [REMOVED in this variant]"}.get(s["origin"], ""))
                      for s in effective_slots(c, a.id)]
        d["variants"] = [f"{x[0]} {x[1]}" for x in c.execute("SELECT id,name FROM outfits WHERE variant_of=?", (a.id,))]
        d["wears"] = [dict(x) for x in c.execute("SELECT date,event_id,worked,failed FROM wears WHERE outfit_id=?", (a.id,))]
    if t != "item_groups": d["photos"] = c.execute("SELECT count(*) FROM photo_links WHERE target_id=?", (a.id,)).fetchone()[0]
    print(json.dumps(d, indent=1, ensure_ascii=False))

def cmd_list(a):
    if a.what == "groups": a.op, a.args = "list", []; return cmd_group(a)
    c = db(); t = {"items": "items", "outfits": "outfits", "events": "events", "makers": "makers"}[a.what]
    q, p = f"SELECT * FROM {t} WHERE 1", []
    if a.category: q += " AND category=?"; p.append(a.category)
    if a.status: q += " AND status=?"; p.append(a.status)
    if a.review: q += " AND needs_review=1"
    if a.search: q += " AND (name LIKE ? OR coalesce(tags,'') LIKE ? OR coalesce(notes,'') LIKE ?)"; p += [f"%{a.search}%"] * 3
    for r in c.execute(q + " ORDER BY id", p):
        d = row_dict(r)
        extra = " | ".join(str(d[k]) for k in ("category", "status", "maker_id", "colours", "tags") if k in d and k not in ("status",) or (k == "status" and d.get(k) not in (None, "owned", "complete")))
        print(f"{d['id']:6} {d['name']}" + (f"  [{extra}]" if extra else "") + ("  ?review" if d.get("needs_review") else ""))

def cmd_queue(a):
    """Enrichment queue: incomplete items ranked by how much they matter."""
    c = db()
    u = outfit_uses(c)
    rows = [{**dict(r), "n_out": len({x["outfit_id"] for x in u.get(r["id"], []) if x["use"] == "primary"})} for r in c.execute(
        "SELECT g.* FROM item_gaps g WHERE g.status IN ('owned','on_order','unknown') AND (g.missing!='' OR g.needs_review=1)")]
    scored = sorted(rows, key=lambda r: -(r["n_out"] * 3 + r["needs_review"] * 2 + len(r["missing"].split())))
    for r in scored[: a.limit]:
        print(f"{r['id']:6} {r['name'][:40]:40} outfits:{r['n_out']} {'REVIEW ' if r['needs_review'] else ''}missing: {r['missing']}")
    print(f"-- {len(rows)} items need attention")

def merge_items(c, target, source):
    """Merge item `source` into `target`, then delete `source`.
    - fields empty on target are filled from source (attrs: missing keys only); target's own values always win
    - photo links move across (target keeps its own hero/crop; source's hero becomes target's hero only if target has none)
    - history, outfit slots, alternates and wear item-lists are re-pointed; a 'note' event records the merge"""
    if target == source: raise ValueError("can't merge an item into itself")
    t = c.execute("SELECT * FROM items WHERE id=?", (target,)).fetchone(); s = c.execute("SELECT * FROM items WHERE id=?", (source,)).fetchone()
    if not t or not s: raise ValueError("no such item")
    skip = {"id", "created_at", "updated_at", "needs_review", "attrs"}
    filled = {k: s[k] for k in s.keys() if k not in skip and s[k] not in (None, "") and t[k] in (None, "")}
    if t["maker_id"] or filled.get("maker_id"): filled.pop("maker_note", None)
    ta = json.loads(t["attrs"]) if t["attrs"] else {}; sa = json.loads(s["attrs"]) if s["attrs"] else {}
    new_attrs = {k: v for k, v in sa.items() if k not in ta and v not in (None, "")}
    if new_attrs: filled["attrs"] = json.dumps({**ta, **new_attrs}, ensure_ascii=False)
    if filled:
        filled["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
        c.execute(f"UPDATE items SET {', '.join(k + '=?' for k in filled)} WHERE id=?", (*filled.values(), target))
    has_hero = c.execute("SELECT 1 FROM photo_links WHERE target_id=? AND role='hero'", (target,)).fetchone()
    moved = 0
    for uuid, role, crop in c.execute("SELECT uuid, role, crop FROM photo_links WHERE target_id=?", (source,)).fetchall():
        if c.execute("SELECT 1 FROM photo_links WHERE uuid=? AND target_id=?", (uuid, target)).fetchone(): continue
        if role == "hero" and has_hero: role = "ref"
        c.execute("INSERT INTO photo_links(uuid,target_type,target_id,role,crop) VALUES(?,?,?,?,?)", (uuid, "item", target, role, crop)); moved += 1
    c.execute("DELETE FROM photo_links WHERE target_id=?", (source,))
    c.execute("UPDATE item_events SET item_id=? WHERE item_id=?", (target, source))
    c.execute("UPDATE outfit_slots SET item_id=? WHERE item_id=?", (target, source))
    # if both were in the same slot of one outfit, keep only the first of the now-identical slots
    for (dup,) in c.execute("""SELECT id FROM outfit_slots WHERE item_id=? AND id NOT IN
                 (SELECT min(id) FROM outfit_slots WHERE item_id=? GROUP BY outfit_id, slot)""", (target, target)).fetchall():
        delete_slot(c, dup)
    def swap(lst):
        ids = [target if x == source else x for x in (lst or "").split(",") if x]
        return ",".join(dict.fromkeys(ids)) or None
    for sid, alt in c.execute("SELECT id, alternates FROM outfit_slots WHERE ','||coalesce(alternates,'')||',' LIKE ?", (f"%,{source},%",)).fetchall():
        c.execute("UPDATE outfit_slots SET alternates=? WHERE id=?", (swap(alt), sid))
    c.execute("UPDATE outfit_slots SET alternates=NULL WHERE item_id=? AND alternates=?", (target, target))  # don't list an item as its own alternate
    for sid, wp in c.execute("SELECT id, with_parts FROM outfit_slots WHERE ','||coalesce(with_parts,'')||',' LIKE ?", (f"%,{source},%",)).fetchall():
        c.execute("UPDATE outfit_slots SET with_parts=? WHERE id=?", (swap(wp), sid))
    c.execute("UPDATE item_groups SET default_item=? WHERE default_item=?", (target, source))
    c.execute("UPDATE OR IGNORE item_requires SET item_id=? WHERE item_id=?", (target, source))
    c.execute("INSERT OR IGNORE INTO item_group_members(item_id, group_id) SELECT ?, group_id FROM item_group_members WHERE item_id=?", (target, source))
    c.execute("DELETE FROM item_group_members WHERE item_id=?", (source,))
    c.execute("UPDATE OR IGNORE item_requires SET requires=? WHERE requires=?", (target, source))
    c.execute("DELETE FROM item_requires WHERE item_id=? AND requires=?", (target, target))
    c.execute("DELETE FROM item_requires WHERE item_id=? OR requires=?", (source, source))   # leftovers that would have duplicated
    c.execute("UPDATE items SET part_of=? WHERE part_of=?", (target, source))
    c.execute("UPDATE items SET part_of=NULL WHERE id=? AND part_of=?", (target, target))
    for wid, items in c.execute("SELECT id, items FROM wears WHERE ','||coalesce(items,'')||',' LIKE ?", (f"%,{source},%",)).fetchall():
        c.execute("UPDATE wears SET items=? WHERE id=?", (swap(items), wid))
    c.execute("INSERT INTO item_events(item_id,date,kind,detail) VALUES(?,?,'note',?)",
              (target, dt.date.today().isoformat(), f"merged duplicate {source} ({s['name']})" + (f"; took {', '.join(k for k in filled if k != 'updated_at')}" if filled else "")))
    c.execute("DELETE FROM items WHERE id=?", (source,))
    return {"target": target, "source": source, "filled": [k for k in filled if k != "updated_at"], "photos_moved": moved}

def cmd_category(a):
    c = db()
    if a.op == "list": print("\n".join(categories(c))); return
    if a.op == "add": set_categories(c, categories(c) + a.names); c.commit(); print("ok"); return
    n = rename_category(c, a.names[0], a.names[1]); c.commit(); print(f"renamed; {n} item(s) updated")

def cmd_dump(a):
    c = db(); n = dump(c, a.out or DUMP); print(a.out or DUMP, n)
def cmd_backup(a):
    c = db(); h = backup(c, a.message or "catalog snapshot", os.environ.get("WARDROBE_COMMIT_TRAILER", "")); print(f"committed {h}" if h else "no changes (or database folder is not a git repo)")
def cmd_restore(a):
    out, v = restore(a.file, a.out); print(f"restored schema v{v} dump → {out}\nOpen it with WARDROBE_DATA, or swap it in for wardrobe.db while the app is closed.")

def cmd_merge(a):
    c = db(); r = merge_items(c, a.target, a.source); c.commit(); print(json.dumps(r))

def cmd_log(a):
    c = db(); log_event(c, a.id.upper(), a.kind, a.date, a.detail, a.event); c.commit(); print("ok")

def cmd_outfit(a):
    c = db()
    if a.op == "new":
        i = create_outfit(c, a.args[0], a.status)
        apply_fields(c, "outfits", i, a.args[1:]); c.commit(); print(i)
    elif a.op == "slot":   # outfit slot O001 face W012   |   outfit slot O001 hands "want:black opera gloves"
        oid, slot, what = a.args[:3]; slot = norm_slot(slot)
        if slot not in SLOTS: print(f"note: slot '{slot}' not in standard list", file=sys.stderr)
        item, want = (None, what[5:]) if what.startswith("want:") else (what, None)
        grp = None
        if item and item.upper().startswith("G"): grp, item = item.upper(), None
        c.execute("INSERT INTO outfit_slots(outfit_id,slot,item_id,want,required,alternates,notes,group_id) VALUES(?,?,?,?,?,?,?,?)",
                  (oid, slot, item, want, 0 if a.optional else 1, a.alt, a.notes, grp)); c.commit(); print("ok")
    elif a.op == "unslot":  # outfit unslot <slot row id>
        delete_slot(c, int(a.args[0])); c.commit(); print("ok")
    elif a.op == "variant":  # outfit variant O006 "Maid kitty — pink"   → new outfit inheriting O006's pieces
        i = create_variant(c, a.args[0].upper(), a.args[1] if len(a.args) > 1 else None, a.status); c.commit(); print(i)
    elif a.op == "fill":    # outfit fill <slot row id> W012|G001
        update_slot(c, int(a.args[0]), {"item_id": a.args[1].upper()}); c.commit(); print("ok")

def cmd_require(a):
    """require W158 W029 [G002 …] [--note …]  |  require W158 --remove W029"""
    c = db(); iid = a.item.upper()
    if not c.execute("SELECT 1 FROM items WHERE id=?", (iid,)).fetchone(): sys.exit("no such item " + iid)
    for ref in [x.upper() for x in a.refs]:
        if a.remove: c.execute("DELETE FROM item_requires WHERE item_id=? AND requires=?", (iid, ref)); continue
        ok = c.execute("SELECT 1 FROM items WHERE id=?" if ref.startswith("W") else "SELECT 1 FROM item_groups WHERE id=?", (ref,)).fetchone()
        if not ok: sys.exit("no such item/group " + ref)
        if requires_cycle(c, iid, ref): sys.exit(f"{ref} already (indirectly) requires {iid}")
        c.execute("INSERT OR REPLACE INTO item_requires(item_id,requires,note) VALUES(?,?,?)", (iid, ref, a.note))
    c.commit(); print("ok", [q["ref"] for q in expand_requires(c, iid)])

def cmd_group(a):
    """group new NAME [W…] | add G W… | remove G W… (or remove W… = from every group) | default G W|- | rename G NAME | list"""
    c = db(); op, args = a.op, a.args
    if op == "list":
        for g in c.execute("SELECT * FROM item_groups ORDER BY id"):
            ms = group_members(c, g["id"])
            print(f"{g['id']:6} {g['name']}  [{', '.join(m['id'] + ('*' if m['default'] else '') + ('' if m['available'] else '†') for m in ms)}]")
        print("(* default, † no longer available)"); return
    if op == "new":
        gid = next_id(c, "item_groups"); c.execute("INSERT INTO item_groups(id,name) VALUES(?,?)", (gid, args[0]))
        for w in args[1:]: add_to_group(c, w.upper(), gid)
        c.commit(); print(gid); return
    if op == "add":
        for w in args[1:]: add_to_group(c, w.upper(), args[0].upper())
    elif op == "remove":
        g = args[0].upper() if args and args[0].upper().startswith("G") else None
        for w in (args[1:] if g else args): remove_from_group(c, w.upper(), g)
    elif op == "default": set_group_default(c, args[0].upper(), None if args[1] == "-" else args[1].upper())
    elif op == "rename": c.execute("UPDATE item_groups SET name=? WHERE id=?", (args[1], args[0].upper()))
    c.commit(); print("ok")

def cmd_event(a):
    c = db(); i = next_id(c, "events")
    c.execute("INSERT INTO events(id,name) VALUES(?,?)", (i, a.name)); apply_fields(c, "events", i, a.set or []); c.commit(); print(i)

def wear_items(c, oid, choose=None):
    """Comma list of what an outfit's wear consisted of. Group slots give the group id ("one of these") unless
       `choose` maps that group (or slot row id) to the specific piece worn."""
    choose = choose or {}; out = []
    for s in live_slots(c, oid):
        g = s.get("group_id")
        worn = (choose.get(str(s["id"])) or choose.get(g) or g) if g and not s["item_id"] else s["item_id"]
        out.append(worn)
        out += (s["with_parts"] or "").split(",")
        p = worn if worn and worn.startswith("W") else slot_piece(c, s)
        for q in expand_requires(c, p) if p else []:
            out.append(choose.get(q["ref"]) or q["ref"])     # a group requirement stays "one of these" unless chosen
    return ",".join(dict.fromkeys(x for x in out if x))

def log_worn(c, item, date, event_id=None, detail=None, wear_id=None):
    """Add a 'worn' history entry unless the piece already has one for this date and event (e.g. a wear re-logged after an
    outfit was rebuilt as a variant). One entry per piece per (date, event): two wears at the same event on the same day —
    or two event-less wears on the same day — share it. Returns True if one was added."""
    if c.execute("SELECT 1 FROM item_events WHERE item_id=? AND kind='worn' AND coalesce(date,'')=coalesce(?,'') AND coalesce(event_id,'')=coalesce(?,'')",
                 (item, date, event_id or None)).fetchone(): return False
    c.execute("INSERT INTO item_events(item_id,date,kind,event_id,detail,wear_id) VALUES(?,?,'worn',?,?,?)", (item, date, event_id or None, detail, wear_id)); return True

def release_worn(c, wear, delete=False, only=None):
    """A wear is going away (or, with `only`, no longer includes those pieces): its 'worn' entries pass to another remaining wear
    that lists the same piece on the same date and event; otherwise they're deleted (delete=True) or kept as plain history
    (delete=False). Returns how many were deleted."""
    n = 0
    legacy = {wear["outfit_id"], (wear.get("lost_outfit") or "").split(" ")[0]} - {None, ""}
    rows = c.execute("""SELECT id, item_id, wear_id FROM item_events WHERE kind='worn' AND coalesce(date,'')=coalesce(?,'') AND coalesce(event_id,'')=coalesce(?,'')
                        AND (wear_id=? OR (wear_id IS NULL AND detail IN (%s)))""" % ",".join("?" * len(legacy) or ["NULL"]),
                     (wear["date"], wear["event_id"], wear["id"], *legacy)).fetchall()
    listed = set((wear["items"] or "").split(",")) | set(only or ())
    for eid, item, wid in rows:
        if only is not None and item not in only: continue
        if wid is None and item not in listed: continue
        other = c.execute("""SELECT id FROM wears WHERE id<>? AND coalesce(date,'')=coalesce(?,'') AND coalesce(event_id,'')=coalesce(?,'')
                             AND ','||coalesce(items,'')||',' LIKE ? ORDER BY id LIMIT 1""", (wear["id"], wear["date"], wear["event_id"], f"%,{item},%")).fetchone()
        if other: c.execute("UPDATE item_events SET wear_id=? WHERE id=?", (other[0], eid))
        elif delete: c.execute("DELETE FROM item_events WHERE id=?", (eid,)); n += 1
        else: c.execute("UPDATE item_events SET wear_id=NULL WHERE id=?", (eid,))
    return n

def set_wear_piece(c, wid, gid, item=None):
    """Record (or change, or un-record with item=None) which piece of group `gid` a logged wear used. The wear's item list
    swaps the group id / previous piece for the new one, requirements follow the piece (added, or dropped if nothing else in
    the wear needs them), and 'worn' history moves with it (an entry another wear that day relies on is kept)."""
    w = c.execute("SELECT * FROM wears WHERE id=?", (wid,)).fetchone()
    if not w: raise DomainError("no such wear")
    w = dict(w); members = set(member_ids(c, gid))
    if not _exists(c, "item_groups", gid): raise DomainError("no such group " + str(gid))
    if item and item not in members: raise DomainError(f"{item} isn't in {gid}")
    toks = [t for t in (w["items"] or "").split(",") if t]
    idx = next((i for i, t in enumerate(toks) if t == gid or t in members), None)
    old, new = (toks[idx] if idx is not None else None), (item or gid)
    if old == new: return toks
    reqs = lambda p: {q["ref"] for q in expand_requires(c, p)} if p else set()
    old_r = reqs(old if old and old.startswith("W") else group_pick(c, gid)); new_r = reqs(item or group_pick(c, gid))
    if idx is None: toks.append(new)
    else: toks[idx] = new
    keep = set().union(*[reqs(t) for t in toks if t.startswith("W") and t not in old_r and t != new]) if toks else set()
    drop = (old_r - new_r - keep) | ({old} if old and old.startswith("W") else set())
    drop.discard(new)
    toks = [t for t in toks if t not in drop] + sorted(new_r - set(toks))
    added = [t for t in [item, *sorted(new_r)] if t and t.startswith("W") and t not in drop and not (t in (w["items"] or "").split(","))]
    c.execute("UPDATE wears SET items=? WHERE id=?", (",".join(dict.fromkeys(toks)) or None, wid))
    gone_ = [t for t in drop if t.startswith("W")]
    if gone_: release_worn(c, {**w, "items": ",".join(toks)}, delete=True, only=gone_)
    for t in added: log_worn(c, t, w["date"], w["event_id"], w["outfit_id"], wid)
    return toks

def cmd_wear(a):
    c = db(); items = a.items
    if not items and a.outfit:
        items = wear_items(c, a.outfit)
    d = a.date or dt.date.today().isoformat()
    wid = c.execute("INSERT INTO wears(outfit_id,event_id,date,items,worked,failed,notes) VALUES(?,?,?,?,?,?,?)",
              (a.outfit, a.event, d, items, a.worked, a.failed, a.notes)).lastrowid
    for it in (items or "").split(","):
        if it.startswith("W") and not log_worn(c, it, d, a.event, a.outfit, wid): print(f"{it}: already logged as worn {d}" + (f" at {a.event}" if a.event else ""), file=sys.stderr)
    c.commit(); print("ok")

def cmd_link(a):
    c = db()
    for u in a.uuids:
        c.execute("""INSERT INTO photo_links(uuid,target_type,target_id,role) VALUES(?,?,?,?)
            ON CONFLICT(uuid,target_type,target_id) DO UPDATE SET role=excluded.role""", (u, table_for(a.target)[:-1], a.target, a.role))  # keeps crop
    c.commit(); print("ok")

# ---------- Photos.app (read-only) ----------
APPLE_EPOCH = dt.datetime(2001, 1, 1)
def cmd_photos_sync(a):
    """Copy Photos.sqlite to a temp dir and index every asset that is in an album (all of its albums) or has a keyword.
    --roots limits which top-level folders are indexed (default: the whole library)."""
    lib = photos_lib(); tmp = tempfile.mkdtemp()
    try:
        for f in ("Photos.sqlite", "Photos.sqlite-wal", "Photos.sqlite-shm"):
            s = os.path.join(lib, "database", f)
            if os.path.exists(s): shutil.copy(s, tmp)
        p = sqlite3.connect(f"file:{tmp}/Photos.sqlite?mode=ro", uri=True)
        jt = [t for (t,) in p.execute("SELECT name FROM sqlite_master WHERE name LIKE 'Z\\_%ASSETS' ESCAPE '\\'")
              if any(r[1].endswith("ALBUMS") for r in p.execute(f"PRAGMA table_info({t})"))][0]
        jc = {r[1]: r[1] for r in p.execute(f"PRAGMA table_info({jt})")}
        acol = [k for k in jc if k.endswith("ASSETS") and not k.startswith("Z_FOK")][0]; bcol = [k for k in jc if k.endswith("ALBUMS")][0]
        kt = [t for (t,) in p.execute("SELECT name FROM sqlite_master WHERE name LIKE 'Z\\_%KEYWORDS' ESCAPE '\\'")][0]
        kcols = [r[1] for r in p.execute(f"PRAGMA table_info({kt})")]
        alb = {r[0]: (r[1], r[2]) for r in p.execute("SELECT Z_PK,ZTITLE,ZPARENTFOLDER FROM ZGENERICALBUM WHERE ZTRASHEDSTATE=0")}
        regular = {r[0] for r in p.execute("SELECT Z_PK FROM ZGENERICALBUM WHERE ZTRASHEDSTATE=0 AND ZKIND=2 AND ZTITLE IS NOT NULL")}
        def path(pk):
            out = []
            while pk in alb and alb[pk][0]: out.append(alb[pk][0].replace("/", "\u2215")); pk = alb[pk][1]  # '/' inside a title → '∕' so paths stay unambiguous
            return "/".join(reversed(out))
        roots = tuple(a.roots or [""])
        kw = {}
        for uuid, k in p.execute(f"""SELECT a.ZUUID, k.ZTITLE FROM {kt} j JOIN ZKEYWORD k ON k.Z_PK=j.{kcols[1]}
                JOIN ZADDITIONALASSETATTRIBUTES aa ON aa.Z_PK=j.{kcols[0]} JOIN ZASSET a ON a.Z_PK=aa.ZASSET"""):
            if k != "Photo Stream": kw.setdefault(uuid, []).append(k)
        member = {}                                     # asset pk → every album path it is in
        for apk, bpk in p.execute(f"SELECT {acol},{bcol} FROM {jt}"):
            if bpk not in regular: continue
            pa = path(bpk)
            if pa and pa.startswith(roots): member.setdefault(apk, set()).add(pa)
        pref = tuple(settings()["photos"]["primary_album_prefixes"])   # albums under these folders win for display
        primary = lambda s: sorted(s, key=lambda x: (not (pref and x.startswith(pref)), x.lower()))[0]
        assets = {k: primary(v) for k, v in member.items()}
        c = db(); n = 0
        c.execute("DELETE FROM photo_albums")              # rebuilt from scratch each sync (albums get renamed / emptied)
        for r in p.execute("SELECT Z_PK,ZUUID,ZDATECREATED,ZFILENAME,ZDIRECTORY,ZKIND,ZFAVORITE FROM ZASSET WHERE ZTRASHEDSTATE=0"):
            pk, uuid, created, fn, d, kind, fav = r
            if pk not in assets and uuid not in kw: continue
            taken = (APPLE_EPOCH + dt.timedelta(seconds=created)).isoformat(timespec="seconds") if created else None
            c.execute("""INSERT INTO photos(uuid,album,taken,filename,kind,keywords,original_rel,favorite) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(uuid) DO UPDATE SET album=excluded.album,keywords=excluded.keywords,favorite=excluded.favorite""",
                      (uuid, assets.get(pk), taken, fn, "video" if kind == 1 else "photo", ",".join(kw.get(uuid, [])) or None,
                       f"originals/{d}/{fn}" if d else None, fav)); n += 1
            for pa in member.get(pk, ()): c.execute("INSERT OR IGNORE INTO photo_albums VALUES(?,?)", (uuid, pa))
        c.execute("UPDATE photos SET album=NULL WHERE album IS NOT NULL AND uuid NOT IN (SELECT uuid FROM photo_albums)")
        c.commit()
        print(f"indexed {n} assets in {c.execute('SELECT count(DISTINCT album) FROM photo_albums').fetchone()[0]} albums")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)   # never leave a copy of the Photos database behind

def thumb_path(lib, uuid, orig_rel):
    for pat in (f"resources/derivatives/{uuid[0]}/{uuid}_1_105_c.jpeg", f"resources/derivatives/{uuid[0]}/{uuid}_1_1*.jpeg",
                f"resources/derivatives/masters/{uuid[0]}/{uuid}*.jpeg"):
        g = glob.glob(os.path.join(lib, pat))
        if g: return g[0]
    if orig_rel and orig_rel.lower().endswith((".jpg", ".jpeg", ".png")) and os.path.exists(os.path.join(lib, orig_rel)):
        return os.path.join(lib, orig_rel)

def cmd_sheet(a):
    """Contact sheet (numbered grid) for an album substring, an item/outfit id, or a keyword."""
    from PIL import Image, ImageDraw, ImageOps
    c = db(); lib = photos_lib()
    if a.key[:1] in "WOE" and a.key[1:].isdigit():
        rows = c.execute("SELECT p.* FROM photos p JOIN photo_links l ON l.uuid=p.uuid WHERE l.target_id=? ORDER BY taken", (a.key,)).fetchall()
    elif a.keyword:
        rows = c.execute("SELECT * FROM photos WHERE ','||keywords||',' LIKE ? AND kind='photo' ORDER BY taken", (f"%,{a.key},%",)).fetchall()
    else:
        rows = c.execute("SELECT * FROM photos p WHERE kind='photo' AND EXISTS (SELECT 1 FROM photo_albums pa WHERE pa.uuid=p.uuid AND pa.album LIKE ?) ORDER BY taken", (f"%{a.key}%",)).fetchall()
    if a.favorites: rows = [r for r in rows if r["favorite"]] or rows
    if len(rows) > a.n:  # spread evenly across the set
        step = len(rows) / a.n; rows = [rows[int(i * step)] for i in range(a.n)]
    tiles, legend = [], []
    for r in rows:
        tp = thumb_path(lib, r["uuid"], r["original_rel"])
        if not tp: continue
        im = ImageOps.exif_transpose(Image.open(tp)).convert("RGB"); im.thumbnail((a.size, a.size))
        tile = Image.new("RGB", (a.size, a.size), "white"); tile.paste(im, ((a.size - im.width) // 2, (a.size - im.height) // 2))
        ImageDraw.Draw(tile).rectangle([0, 0, 34, 22], fill="black"); ImageDraw.Draw(tile).text((4, 4), str(len(tiles) + 1), fill="white")
        tiles.append(tile); legend.append(f"{len(tiles)}\t{r['uuid']}\t{r['taken']}\t{r['album']}\t{r['keywords'] or ''}")
    if not tiles: sys.exit("no thumbnails found")
    colsn = min(a.cols, len(tiles)); rowsn = (len(tiles) + colsn - 1) // colsn
    sheet = Image.new("RGB", (colsn * a.size, rowsn * a.size), "white")
    for i, t in enumerate(tiles): sheet.paste(t, ((i % colsn) * a.size, (i // colsn) * a.size))
    safe = "".join(ch if ch.isalnum() else "_" for ch in a.key)[:60]
    os.makedirs(os.path.join(DATA, "contact-sheets"), exist_ok=True)
    out = os.path.join(DATA, "contact-sheets", f"{safe}.jpg"); sheet.save(out, quality=82)
    open(out[:-4] + ".tsv", "w").write("\n".join(legend) + "\n"); print(out)

# ---------- views ----------
def cmd_export(a):
    c = db(); L = [f"# Wardrobe catalog — exported {dt.date.today()}", ""]
    L.append("## Outfits"); 
    for o in c.execute("SELECT * FROM outfits ORDER BY status, id"):
        L.append(f"\n### {o['id']} {o['name']}  _{o['status']}_" + ("  ⚠ review" if o["needs_review"] else ""))
        if o["concept"]: L.append(o["concept"])
        if o["variant_of"]: L.append(f"_variant of {o['variant_of']}_")
        nm = lambda i: (c.execute("SELECT name FROM items WHERE id=?", (i,)).fetchone() or [""])[0]
        for s in effective_slots(c, o["id"]):
            tag = {"inherited": " ·inherited", "override": " ·swapped", "removed": " ·REMOVED"}.get(s["origin"], "")
            L.append(f"- **{s['slot']}**: " + (f"{s['item_id']} {nm(s['item_id'])}" if s["item_id"] else f"any of {s['group_id']}" if s.get("group_id") else f"_gap — {s['want']}_") + ("" if s["required"] else " (optional)") +
                     (f" + parts {s['with_parts']}" if s["with_parts"] else "") +
                     ("".join(f" + requires {q['ref']}" for q in expand_requires(c, slot_piece(c, s))) if slot_piece(c, s) else "") + tag)
    L.append("\n## Items")
    for cat, in c.execute("SELECT DISTINCT coalesce(category,'(uncategorised)') FROM items ORDER BY 1"):
        L.append(f"\n### {cat}")
        for r in c.execute("SELECT i.*, g.missing FROM items i JOIN item_gaps g ON g.id=i.id WHERE coalesce(i.category,'(uncategorised)')=? ORDER BY i.id", (cat,)):
            gl = ", ".join(g["id"] for g in groups_of(c, r["id"]))
            bits = [x for x in (r["maker_id"], r["colours"], r["status"] if r["status"] != "owned" else None, f"groups {gl}" if gl else None) if x]
            L.append(f"- {r['id']} **{r['name']}**" + (f" — {', '.join(bits)}" if bits else "") + (f" (part of {r['part_of']}{': ' + r['part_role'] if r['part_role'] else ''})" if r["part_of"] else "") + ("  ⚠" if r["needs_review"] else ""))
    os.makedirs(os.path.join(DATA, "exports"), exist_ok=True)
    out = os.path.join(DATA, "exports", "catalog.md"); open(out, "w").write("\n".join(L) + "\n"); print(out)

def cmd_check(a):
    c = db(); issues = find_issues(c)
    for x in issues:
        tgt = x.get("outfit_id") or x.get("item_id") or ""
        print(f"[{x['severity']}] {ISSUE_KINDS[x['kind']][1]}: {tgt} {x['text']}" + (f"  (also affects {', '.join(x['affects'])})" if x.get("affects") else ""))
    n = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("items", "item_groups", "outfits", "events", "makers", "photos", "photo_links")}
    print(json.dumps(n), "problems:", sum(x["severity"] == "problem" for x in issues), "warnings:", sum(x["severity"] == "warning" for x in issues))

def main():
    ap = argparse.ArgumentParser(description=__doc__); sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("init")
    p = sp.add_parser("add", help="quick-add items: add 'name' ['name2'...] [--set field=value ...]"); p.add_argument("names", nargs="+"); p.add_argument("--set", nargs="*"); p.add_argument("--review", action="store_true")
    p = sp.add_parser("set", help="set ID field=value [attrs.key=value]"); p.add_argument("id"); p.add_argument("fields", nargs="+")
    p = sp.add_parser("show"); p.add_argument("id")
    p = sp.add_parser("list"); p.add_argument("what", nargs="?", default="items", choices=["items", "outfits", "events", "makers", "groups"])
    p.add_argument("--category"); p.add_argument("--status"); p.add_argument("--search"); p.add_argument("--review", action="store_true")
    p = sp.add_parser("queue", help="enrichment queue"); p.add_argument("--limit", type=int, default=20)
    p = sp.add_parser("log", help="log ID kind [detail]"); p.add_argument("id"); p.add_argument("kind"); p.add_argument("detail", nargs="?"); p.add_argument("--date"); p.add_argument("--event")
    p = sp.add_parser("outfit", help="outfit new NAME [f=v..] | slot OID SLOT ITEM|want:desc | fill SLOTROW ITEM | unslot SLOTROW")
    p.add_argument("op", choices=["new", "slot", "fill", "unslot", "variant"]); p.add_argument("args", nargs="+"); p.add_argument("--status"); p.add_argument("--optional", action="store_true"); p.add_argument("--alt"); p.add_argument("--notes")
    p = sp.add_parser("group", help="interchangeable groups: new NAME [W…] | add G W… | remove G W… (remove W… = all groups) | default G W|- | rename G NAME | list")
    p.add_argument("op", choices=["new", "add", "remove", "default", "rename", "list"]); p.add_argument("args", nargs="*")
    p = sp.add_parser("require", help="require ITEM REF… [--note …] | require ITEM --remove REF…   (REF = W… or G…: always worn with ITEM)")
    p.add_argument("item"); p.add_argument("refs", nargs="+"); p.add_argument("--remove", action="store_true"); p.add_argument("--note")
    p = sp.add_parser("event"); p.add_argument("name"); p.add_argument("--set", nargs="*")
    p = sp.add_parser("wear"); p.add_argument("--outfit"); p.add_argument("--event"); p.add_argument("--date"); p.add_argument("--items"); p.add_argument("--worked"); p.add_argument("--failed"); p.add_argument("--notes")
    p = sp.add_parser("link", help="link TARGET_ID uuid [uuid...] --role ref|hero|detail|damage"); p.add_argument("target"); p.add_argument("uuids", nargs="+"); p.add_argument("--role", default="ref")
    p = sp.add_parser("photos-sync"); p.add_argument("--roots", nargs="*", default=[])
    p = sp.add_parser("sheet"); p.add_argument("key"); p.add_argument("--keyword", action="store_true"); p.add_argument("--favorites", action="store_true")
    p.add_argument("--n", type=int, default=16); p.add_argument("--cols", type=int, default=4); p.add_argument("--size", type=int, default=360)
    p = sp.add_parser("merge", help="merge TARGET SOURCE: fold duplicate SOURCE into TARGET, delete SOURCE"); p.add_argument("target"); p.add_argument("source")
    p = sp.add_parser("category", help="category rename OLD NEW | add NAME | list"); p.add_argument("op", choices=["rename", "add", "list"]); p.add_argument("names", nargs="*")
    p = sp.add_parser("dump", help="write the catalog to database/catalog.sql (or --out)"); p.add_argument("--out")
    p = sp.add_parser("backup", help="dump + commit to the database git repo"); p.add_argument("-m", "--message")
    p = sp.add_parser("restore", help="build a new .db from a dump (live db untouched)"); p.add_argument("file"); p.add_argument("--out")
    sp.add_parser("export"); sp.add_parser("check")
    a = ap.parse_args()
    try: globals()["cmd_" + a.cmd.replace("-", "_")](a)
    except (DomainError, SchemaTooNew) as e: sys.exit(str(e))

if __name__ == "__main__": main()
