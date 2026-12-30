# Wardrobe Catalog — Strategy

**Audience:** future Claude sessions (and the owner, re-orienting). Read this first, then **`../database/PERSONAL.md`**
if it exists — who the owner is, their style vocabulary, related private libraries and their Photos conventions live there,
not in this repo. This repo is code only; keep personal details and data out of it.
Before changing anything platform-specific (Photos, thumbnails, sandbox, launcher), read `PORTABILITY.md` and add a log entry there.

## Every code change — checklist
1. **Tests first in mind.** Before changing behaviour, find the tests that cover it (`grep -rn <function> tests/`); after the change,
   run the whole suite (`python3 -m unittest discover -s tests -t .`, ~5 s). Every bug fix gets a test that fails without it; every new
   rule, field, Issues kind or domain operation gets one. A change that makes a test fail is a behaviour change — fix the code, or
   update the test *on purpose* and say why in the commit message. Never commit with the suite failing.
2. **Docs in the same commit.** Update whatever the change makes untrue or incomplete: this file (model, rules, Issues list,
   workflows, settings, gotchas), `PORTABILITY.md` (inventory and a cross-platform log entry for anything platform-related or shared),
   the docstrings/comments next to the code, `schema.sql` comments, and `--help` text. Re-read the section you touched.
3. **Schema changes** follow "Schema changes" below (additive step + `schema.sql` + extend `tests/test_migrations.py`).
4. **Shared rules** go in the domain operations ("Rules live in one place"), never duplicated in serve.py or a cmd_*.
5. Commit code (app repo) and data (database repo) separately; run `wardrobe.py check` after anything that touches data.

## What lives here
```
~/Documents/wardrobe/
├── app/                   ← SOURCE CODE — its own git repo
│   ├── STRATEGY.md        ← this file
│   ├── wardrobe.py        ← CLI + all model logic (stdlib; Pillow only for contact sheets). `python3 wardrobe.py -h`
│   ├── serve.py           ← local web app: JSON API + static/index.html, 127.0.0.1:47615 (next free port if taken)
│   ├── static/index.html  ← browser/editor UI (vanilla JS, no build, no network)
│   ├── schema.sql         ← schema for a fresh database (existing ones are upgraded by migrate() in wardrobe.py)
│   ├── Wardrobe.command   ← double-click: starts the app (inside the wardrobe.sb sandbox) and opens it
│   ├── PORTABILITY.md     ← macOS-specific dependencies, the plan for Linux, and a cross-platform change log
│   ├── wardrobe.sb        ← macOS sandbox profile: writes only to the data folder + user temp, network only to localhost
│   ├── test-sandbox.sh    ← run in Terminal to verify the sandbox (allowed vs blocked actions)
│   └── tests/             ← stdlib unittest suite (scratch catalogs only) — see Tests
└── database/              ← DATA — a separate git repo (never mix code and data)
    ├── PERSONAL.md        ← owner, tone, conventions, standing preferences (read after this file)
    ├── settings.json      ← per-user app defaults (see Settings); optional
    ├── wardrobe.db        ← live SQLite catalog, journal_mode=PERSIST (the -journal file is expected). NOT committed.
    ├── catalog.sql        ← text dump of the catalog — this is what's committed (see Backups)
    ├── cache/             ← thumbnails converted with sips, crop working files (rebuildable, ignored)
    ├── contact-sheets/    ← generated photo grids + .tsv legends (ignored)
    └── exports/catalog.md ← human-readable dump (ignored)
```
The app finds its data at `../database` relative to wardrobe.py; override with `WARDROBE_DATA=/path`.

## Backups (database repo)
- `wardrobe.py backup -m "what changed"` writes `catalog.sql` and commits it to the database repo (no-op if nothing changed).
  Do this after any batch change. The app also snapshots on every start, and wardrobe.py snapshots automatically
  **before any schema upgrade**.
- Each dump is versioned against the schema: its header records `schema_version` and the `app_commit` that wrote it, and it
  contains the full CREATE statements for that schema. The first commit at each schema version is tagged `schema-vN`; commit
  messages end with `schema vN · app <commit>`.
- Dumps skip the rows of `photos` / `photo_albums` (the Photos index; rebuild with `photos-sync`). Everything the user entered —
  items, outfits, slots, events, makers, history, wears, photo links and crops — is included.
- Going back in time: `git -C database log` / `git -C database show <commit>:catalog.sql > /tmp/old.sql`, then
  `wardrobe.py restore /tmp/old.sql` builds a NEW database (the live one is never touched); newer code upgrades older schemas.
  To run exactly the matching code, check out `app` at the recorded app commit. Swap a restored db in only while the app is closed.
- Code changes are committed to the app repo separately; never commit data there.

## Schema changes (migrations)
- **On open** (`wardrobe.db()`, used by the app at startup and by every CLI command): an empty database gets the current schema
  from `schema.sql` (no `init` needed); a database whose schema is **newer than the code refuses to open** (the app and CLI exit with
  "update the app"; nothing is changed); an older one is upgraded by running every still-needed step in `_migration_steps()`.
- **Before upgrading**, a plain copy is always saved as `database/wardrobe-before-v<N>.db` (works without git; `*.db` is git-ignored),
  plus a git snapshot of the dump if the database folder is a git repo. If the copy can't be written, the upgrade doesn't happen.
- Each step is detected by what it adds (a column or table), runs in **one transaction** and stamps `meta.schema_version`; a failure
  rolls that step back, so a retry simply resumes.
- **Adding a schema change:** append a step to `_migration_steps()` and bump `SCHEMA_VERSION`; make the same change in `schema.sql`
  so new installs get it (a fresh database must match an upgraded one — compare table/column lists). Keep it **additive**: add columns,
  tables, indexes, views; never rename or drop. A renamed *value* is a data clean-up applied on open (e.g. `SLOT_ALIASES`).
  Test by restoring an old tagged dump (`git -C database show schema-v5:catalog.sql`) into a scratch folder and opening it.
- Older app code on a newer catalog is not supported — it refuses to start; update the app.
- `wardrobe-before-v<N>.db` copies accumulate (one per upgrade); delete old ones once the upgraded catalog has been in use a while.
- `tests/test_migrations.py` upgrades a v1 and a v5 catalog (`tests/fixtures/schema_v5.sql`, structure only) and checks the
  result matches a fresh one — extend it when adding a step.

## Rules live in one place
Every change the CLI and the API both make goes through the **domain operations** in wardrobe.py (section "domain operations"):
`log_event`, `create_outfit`, `create_variant`, `set_variant_of`, `set_part_of`, `set_group_default`,
`add_to_group`, `remove_from_group`, `set_groups`, `update_slot` / `slot_values`, `delete_slot`, `delete_item`, `log_worn` / `release_worn`, `merge_items`. They validate (loops,
unknown ids, `attrs` must be a JSON object, slot fields whitelisted) and raise `DomainError`, which the API answers with 400 and
the CLI prints. **Don't write a second copy of a rule in serve.py or a cmd_*** — add or extend a domain operation and call it from
both. Library code never calls `sys.exit` (only `main()` does); a catalog newer than the code raises `SchemaTooNew`.

## Model
- **items** (W###) — a physical piece. Only `name` is required. `needs_review=1` = Claude guessed; confirm with user before relying on it. `attrs` JSON holds category-specific extras (kig: character, eyes, vision, case dims).
- **Ids** (W/O/E/G + number) are **never reused**: `next_id()` keeps a high-water mark per prefix in `meta` (`last_id_W` …), so an id
  written on a storage bag or in an old wear list never comes to mean a different piece.
- **item_events** — append-only ledger: ordered/received/acquired/worn/damaged/repaired/lent/sold/retired. Logging an event updates
  status/condition as a side effect (`log_event`). **'worn' entries:** one per piece per (date, event) — `log_worn()` skips a
  duplicate, so two wears at the same event on the same day (or two event-less wears that day) share the entry; `wear_id` (v8)
  records which wear logged it, and deleting a wear passes shared entries to another wear (`release_worn`). Editing a wear's
  date or pieces does not rewrite history entries.
- **outfits** (O###) — status concept|partial|complete|retired. **outfit_slots** hold item_id OR a `want` text (= a gap). `alternates` = substitutes (the basis of travel backups).
- **events** (E###) — events, shoots, outings, trips (`parent_id` for nights within a trip; `luggage` JSON for bag limits).
- **wears** — what was actually worn where, and what worked / failed. This is the memory of "what works"; weight it heavily when suggesting.
  A wear needn't have an outfit (ad-hoc pieces). When its outfit is deleted, `lost_outfit` (v8) remembers it and Issues offers
  re-attach / delete (`orphan-wear`).
  Which piece of a group was worn can be recorded at logging time or **afterwards** (`set_wear_piece()`; API
  `PATCH /api/wears/<id>/piece {group_id, item_id|null}`; a chooser per group slot on each wear in the outfit's Worn list). The
  wear's item list swaps the group id / previous piece for the new one; requirements follow the piece; 'worn' history moves with it.
  A wear logged as "one of the group" includes what the group's usual pick requires.
- **Outfit variants** (schema v3) — `outfits.variant_of` points at a base outfit. A variant inherits the base's pieces live; its own `outfit_slots` rows are either
  additions, overrides (`base_slot_id` = the base row replaced) or removals (`base_slot_id` + `removed=1`). Always read pieces through `effective_slots()` /
  `live_slots()` and usage through `outfit_uses()` in wardrobe.py — raw `outfit_slots` queries miss inherited pieces. Variants can nest; `detach_variant()`
  flattens one; `attach_variant()` turns a standalone outfit into a variant keeping only its differences. CLI: `outfit variant O008 "name"`.
  Each effective piece carries a **`lineage`** (the base row id plus overrides of it on the way down); an override matches if its
  `base_slot_id` is anywhere in that lineage, so a middle variant customising a piece doesn't cut off its descendants. Anything that
  changes or removes rows — detach, re-parent (attach), deleting a slot (`delete_slot`), merge de-duplication — calls
  `repair_descendants()`: reverting re-points descendants at the base piece; a truly gone piece turns their swaps into additions and
  drops their removals. An override whose base piece is gone anyway is **`stale`**: not counted, shown struck out, reported by Issues.
- **Item parts** (schema v3) — `items.part_of` + `part_role` (faceplate, attachment, wig, eyes, ears…): alternate faceplates/attachments of a kig mask, a helmet's ears, etc.
  A slot's `with_parts` lists which parts are fitted for that look; packing should include fitted parts.
- **Interchangeable groups** (schema v6, G###; several per piece since v9) — `item_groups` (name, optional `default_item`) +
  `item_group_members(item_id, group_id)`: pieces that can stand in for each other, e.g. "black implant suits" and "black suits" —
  one suit can be in both. (`items.group_id` held the single group in v6–v8 and is unused since.) An outfit slot can name `group_id`
  instead of `item_id` ("any of these"); the piece used is `group_pick()` (that group's default if usable, else its first usable member).
  `pinned=1` on a slot = this specific piece on purpose, even though it's in a group. A wear's `items` list may hold a group id
  (= one of that group, unspecified) or the specific piece; only real items get 'worn' history entries. Group members count as
  using an outfit (`outfit_uses()` use = "group"). For travel, a group slot's other members are natural backups. Membership goes
  through `add_to_group` / `remove_from_group` / `set_groups` (leaving a group clears that group's default only). CLI:
  `group new NAME [W…] | add G W… | remove G W… | remove W… (all groups) | default G W|- | rename G NAME | list`;
  `set W001 groups=G001,G003`; `outfit fill <row> G001`. API: `POST /api/groups/<G>/members {item_id}`, `DELETE /api/groups/<G>/members/<W>`.
- **Requirements** (schema v7) — `item_requires(item_id, requires, note)`: hard dependencies. `requires` is a W… (that piece) or a G… (any piece
  of that group; its `group_pick()` is what gets packed). Wearing a piece always brings what it requires, transitively (`expand_requires()`;
  loops are refused by `requires_cycle()`). Use this — not parts — for padding/breast forms/hip pads that several suits need: a part belongs to one
  item, a requirement can be shared. Required pieces count as outfit use ("required"), go into wear lists, and Issues flags gone ones
  (`gone-required`). **Packing must include every slot piece's `expand_requires()`.** CLI: `require W158 W029 [G…] [--note …]`, `require W158 --remove W029`.
- **Issues** — `find_issues()` in wardrobe.py is the single source of "what needs fixing": pieces no longer owned, damaged/lent pieces,
  gone backups and fitted parts, gone required pieces, group slots with nothing left, gone group defaults, stale variant changes,
  gaps in 'complete' outfits, empty outfits, duplicate pieces, broken variant/part links, unknown makers, wears whose outfit was
  deleted, pieces that could be a group slot (info), review flags. `ISSUE_KINDS` lists them; serve.py builds the fixes. Variant-aware:
  an inherited problem is reported once, on the outfit that owns the row. Retired outfits are skipped. Shown in the app's Issues tab (with one-click
  fixes) and by `wardrobe.py check`. Run it after any batch change and before trip packing.
- **photo_links.crop** (schema v2) — optional JSON [x,y,w,h] as 0-1 fractions; a 3:4 area used when that photo is the record's thumbnail. Migrated automatically by `wardrobe.db()`.
- **photo_albums** (schema v4) — every album each photo is in (a photo is often in several). Filter by album through this table; `photos.album` is only the primary one, for display.
- **photos / photo_links** — read-only index of Photos.app (every album in the library, plus keyworded assets). Photos is never written to.

## Photos
- The owner's album and keyword conventions (how a shoot album maps to an outfit, an event album to wears, per-piece albums)
  are in `../database/PERSONAL.md`.
- New photos land via iCloud; re-run `wardrobe.py photos-sync` (copies Photos.sqlite to a temp dir; safe while Photos is open),
  or use ⟳ Sync from Photos in the app. Every album is indexed; a photo's "primary" album (for display) prefers the folders in
  `settings.json` → `photos.primary_album_prefixes`.

## Settings (`../database/settings.json`, optional)
Per-user defaults the code reads through `wardrobe.settings()`; anything missing falls back to neutral defaults.
- `photos.primary_album_prefixes` — album paths to prefer as a photo's primary album (e.g. `["Costumes/"]`).
- `photos.default_open_folders` — folders open in the photo browser until the user has opened/closed folders themselves.
- `photos.library` — path to the Photos library if it isn't `~/Pictures/Photos Library.photoslibrary`. `WARDROBE_PHOTOS_LIB`, if set,
  wins (and is used exclusively).

## Workflows
- **Quick add:** `add "name" "name" … [--set category=… colours=…] [--review]`.
- **Flesh out:** `queue` ranks incomplete items (outfit usage > review flag > missing fields). Session mode: walk the queue, ask for weight (luggage scale), packed size, storage spot, condition; `sheet W###` to see linked photos.
- **From photos:** `sheet "<album substring>" --favorites` → look → create/link items & outfits; `link <ID> <uuid…> --role hero`.
- **Outfits / travel / shopping:** see the wardrobe skills.

## Browser app
`python3 app/serve.py` (or double-click app/Wardrobe.command) → http://localhost:47615. Views: Items, Outfits, Events, Photos,
Queue, Issues, Lists (interchangeable groups, makers, categories).
Edits save on change (no Save button); deep links like `#items:W007`. The CLI and the app share wardrobe.db, so either can be used at any time.
Terminal needs Full Disk Access to read the Photos library (thumbnails, sync); without it everything else still works.
API is plain JSON under /api (see ROUTES in serve.py), so Claude can also use it while the app runs. The server answers only
requests addressed to its own `localhost:<port>` / `127.0.0.1:<port>` (blocks DNS rebinding) and accepts writes only from that
origin or from non-browser clients (no Origin header). Browsers drop idle keep-alive connections all the time; `serve.Server` ignores those
(connection reset / broken pipe) instead of printing tracebacks — any other error in the terminal is real.

## Sandbox
`Wardrobe.command` runs the server under `sandbox-exec -f wardrobe.sb`: file writes are limited to the data folder and the
user's private temp area (Photos sync copies Photos.sqlite there), and network to localhost. Reads are unrestricted (Photos
library, system). Children (git, sips, `open`) inherit it. The server prints "sandbox: on" at startup; `WARDROBE_NO_SANDBOX=1`
disables it. sandbox-exec can't start inside another sandbox, so test with `./test-sandbox.sh` from Terminal.
Running `python3 serve.py` directly (and the CLI) is not sandboxed.

## Tests
`cd app && python3 -m unittest discover -s tests -t .` — stdlib only, ~5 s, Python 3.9+. Every test builds its own catalog in a
temp folder (`tests/support.py`) and runs real CLI commands and API handlers against it; nothing touches the real database or
Photos (`WARDROBE_PHOTOS_LIB` points at nothing during tests). Add a test with every bug fix and every new rule; run the suite
before committing.

## Gotchas
- SQLite stays in PERSIST journal mode (the device shell historically couldn't delete files; harmless on macOS).
- Some shoots have HEIC originals with no JPEG derivative → `sheet` reports "no thumbnails"; convert on demand if needed.
- Records with `needs_review=1` are Claude's guesses (early imports from photos); confirm with the owner before relying on them.
