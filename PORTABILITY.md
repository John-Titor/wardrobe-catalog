# Portability: macOS ↔ Linux

**Status:** plan only — nothing here has been implemented yet. The app currently runs on macOS only.
**Goal:** let people on Linux run the catalog against their own photos and data, without making the macOS version worse.
**Audience:** whoever works on either platform next (human or Claude). Keep this file current: the inventory says *what*
is platform-specific, the plan says *how* to isolate it, and the log records anything one side does that affects the other.

---

## 1. Ground rules (both platforms)

- **One codebase, thin platform seams.** Platform-specific code lives behind a small number of interfaces (§3). Core logic
  (catalog model, variants, parts, issues, backups, web UI) must not import or assume any one platform.
- **Feature-detect, don't OS-sniff,** where practical (`shutil.which("sips")`, "does this path exist"); use `sys.platform`
  only to pick defaults.
- **Defaults per platform, overrides via settings.** Anything a user might need to point elsewhere goes in
  `database/settings.json` (or an env var), never hard-coded.
- **Stdlib first.** The core stays Python-stdlib-only. Platform backends may need optional packages; list them per backend
  and degrade gracefully (feature off + clear message) when they're missing.
- **No regressions on the other side.** A change made for one platform gets a log entry (§6) if it touches shared code,
  shared data, or behaviour the other platform relies on.

---

## 2. Inventory — what is platform-specific today

Effort: S = hours, M = a day or two, L = several days. "Cross-impact" = would the replacement change shared code or data
that macOS (or Linux) also uses.

| # | Area | macOS today | Where in code | Linux replacement (candidates) | Effort | Cross-impact |
|---|------|-------------|---------------|--------------------------------|--------|--------------|
| 1 | **Photo library index** (albums, folder tree, keywords, favourites, dates, trashed state) | Reads a *copy* of Apple Photos' private Core Data database (`Photos.sqlite`: `ZASSET`, `ZGENERICALBUM`, `ZKEYWORD`, `Z_nnASSETS` join tables whose names vary by Photos version) | `wardrobe.py`: `cmd_photos_sync`, `photos_lib` | **Folder backend**: directory tree = albums, file metadata = keywords/rating/date. Optional backends for photo managers with their own DB: digiKam, Shotwell, darktable (all SQLite), or Immich / PhotoPrism (HTTP API). | L | **Yes** — needs the PhotoSource seam (§3.1) and a schema change (§4) |
| 2 | **Photo files & thumbnails** | Originals at `originals/<x>/<UUID>.<ext>`; thumbnails reused from Photos' own JPEG derivatives (`resources/derivatives/<x>/<UUID>_1_105_c.jpeg`) | `wardrobe.py`: `thumb_path`; `serve.py`: `image_path` | Generate and cache thumbnails ourselves (Pillow) in `database/cache/thumbs`; originals are plain files under the library root | M | Yes — thumbnail generation moves behind the ImageSource seam; macOS keeps reusing derivatives |
| 3 | **Asset identity** | Apple asset UUID (`ZUUID`) is the primary key of `photos` and what `photo_links` point at | schema `photos.uuid`, `photo_links.uuid`, the `/thumb/<uuid>` and `/photo/<uuid>` routes | Stable id per backend: content hash (survives moves/renames) or the photo manager's own id | M | **Yes** — a schema change adds `photos.source` + keeps ids opaque strings (§4) |
| 4 | **Capture dates** | Core Data timestamps (seconds since 2001-01-01) | `APPLE_EPOCH` in `wardrobe.py` | EXIF `DateTimeOriginal` (Pillow / exiftool), else file mtime | S | No (inside the backend) |
| 5 | **Keywords** | `ZKEYWORD` tables | photos-sync | XMP `dc:subject` / IPTC Keywords (exiftool, or `pyexiv2`), or the photo manager's tags | S–M | No |
| 6 | **Favourites** | `ZASSET.ZFAVORITE` | photos-sync | XMP/EXIF rating ≥ N (configurable), or the manager's "pick"/favourite flag | S | No |
| 7 | **Photo vs video** | `ZASSET.ZKIND` | photos-sync | MIME type / extension | S | No |
| 8 | **HEIC → JPEG conversion** | `/usr/bin/sips` (built in) | `serve.py`: `image_path` | `pillow-heif` (Python), `heif-convert` (libheif), or ImageMagick / libvips | S | Yes — goes behind the ImageConverter seam; macOS can keep `sips` or switch to Pillow if both work |
| 9 | **Library location** | `~/Pictures/Photos Library.photoslibrary`, `settings.json` `photos.library`, or `WARDROBE_PHOTOS_LIB` (exclusive when set) | `photos_lib()` | `settings.json` → `photos.backend` + `photos.root`; sensible default (`$XDG_PICTURES_DIR` or `~/Pictures`) | S | Done: the VM-only path is gone; `photos.library` is the setting |
| 10 | **Library access permission** | Full Disk Access / Photos privacy (TCC) for whatever runs the server; startup warning tells the user | `serve.py` startup | Plain POSIX permissions; if the user runs a sandboxed photo app (Flatpak), its library may be inside `~/.var/app/…` | S | No (message text per platform) |
| 11 | **New-photo arrival** | iCloud Photos syncs into the library; user clicks ⟳ Sync from Photos | UI + photos-sync | User's own sync (Syncthing, Nextcloud, camera import); same ⟳ button rescans; optionally inotify later | S | No |
| 12 | **Server sandbox** | `sandbox-exec -f wardrobe.sb` (deprecated but shipped): writes only to the data folder + user temp, network localhost only | `wardrobe.sb`, `Wardrobe.command`, `test-sandbox.sh`, `serve.py` startup probe | **bubblewrap** (`bwrap --ro-bind / / --bind $DATA $DATA --unshare-net`… — but unshare-net also blocks localhost from the browser, so use a separate net policy), **systemd-run --user** with `ProtectSystem=strict`, `ProtectHome=read-only`, `ReadWritePaths=$DATA`, `IPAddressDeny=any` + `IPAddressAllow=localhost` (IP filtering needs cgroup-BPF support, which `--user` managers may not have — verify per distro), or **Landlock** applied in-process (Linux ≥ 5.13; restricts writes; network rules need ≥ 6.7) | M | Yes — the startup probe and "sandbox: on" message are shared; each platform supplies its own launcher/profile and test script |
| 13 | **User temp area** | `/private/var/folders/<x>/<y>` (parent of `$TMPDIR`), needed because Photos sync copies `Photos.sqlite` there and `xcrun` caches there | `Wardrobe.command`, `test-sandbox.sh` | `tempfile.gettempdir()` / `$XDG_RUNTIME_DIR`; folder backends may not need a temp copy at all | S | No |
| 14 | **Launcher** | `Wardrobe.command` (double-click opens Terminal); browser opened with `webbrowser` | `Wardrobe.command`, `serve.py` | `wardrobe.sh` + optional `.desktop` entry; `webbrowser` already uses `xdg-open` | S | No |
| 15 | **"Already running?" / free port** | Pure Python | `serve.py` | — already portable | — | — |
| 16 | **UI wording** | "Sync from Photos", "Photos library", Full Disk Access hint | `static/index.html`, `serve.py` | Neutral "photo library" wording, backend-specific hints from the API | S | Yes (shared UI strings) |
| 17 | **UI fonts** | `-apple-system, BlinkMacSystemFont, "SF Pro Text"` first | `static/index.html` CSS | Put `system-ui` first; keep Apple names as fallbacks | S | Yes, trivially |
| 18 | **Contact sheets** | Pillow (optional) | `wardrobe.py sheet` | Same; reads thumbnails through the ImageSource seam | S | Follows #2 |
| 19 | **Docs** | Paths and steps written for macOS (`~/Documents/wardrobe`, Full Disk Access, `.command`) | `STRATEGY.md`, comments | Platform notes per section; `~/Documents/wardrobe` is only a convention (data folder is already configurable via `WARDROBE_DATA`) | S | Yes |

**Already portable** (no action): SQLite catalog + migrations, the web server (stdlib `http.server`), the whole web UI,
variants / parts / issues logic, backups (`git` + text dumps), `settings.json`, `WARDROBE_DATA`, `WARDROBE_PORT`.

**Personal, not part of the app** (stays out of this repo on both platforms): anything in `database/PERSONAL.md`
(owner, conventions, related private libraries such as a measurements library).

---

## 3. Plan — isolating the dependencies (do in this order)

### Phase 0 — decisions (before writing code)
- Which Linux photo setups to support first. Suggested: **(a) plain folder tree** (covers most people, any file manager,
  Syncthing/Nextcloud users), then **(b) digiKam** (most common Linux photo manager with albums + tags in SQLite).
  Immich/PhotoPrism later if asked.
- Python floor (suggest 3.9+ for both platforms).
- Optional packages policy: `Pillow` (contact sheets, thumbnails), `pillow-heif` (HEIC), `exiftool` *or* `pyexiv2`
  (keywords/ratings). Ship `requirements-optional.txt`; never required for core use.
- Whether one catalog database must be **shareable across platforms** (same person on Mac and Linux). Default answer:
  *no* — each install indexes its own library. If yes, see §4 "mixed sources".

### Phase 1 — seams, no behaviour change on macOS
Create a small `platforms/` package (names indicative):

1. **`PhotoSource`** — the only thing that knows about a photo library.
   `scan() -> iterable[Asset(id, albums[], keywords[], favourite, taken, kind, rel_path)]`, `name`, `root`.
   Move today's Photos.sqlite code into `platforms/apple_photos.py` unchanged; `cmd_photos_sync` just calls the
   configured source and writes the same `photos` / `photo_albums` rows.
2. **`ImageSource`** — `thumbnail(id, size) -> path`, `full(id) -> path`. Apple implementation keeps reusing derivatives
   and `sips`; a generic implementation renders with Pillow into `database/cache/thumbs/`.
3. **`ImageConverter`** — HEIC/other → JPEG: `sips` | `pillow-heif` | `heif-convert` | ImageMagick, first available wins.
4. **Launcher + sandbox** — per-platform launcher scripts sharing one contract: set `WARDROBE_DATA`, pass the data path
   and temp path to the sandbox, run `serve.py`. The startup probe in `serve.py` (try a write outside the data folder)
   stays shared and platform-neutral. Each platform keeps its own `test-sandbox.*` with the same 10 checks.
5. **Settings keys** (all optional): `photos.backend` (`apple-photos` | `folder` | `digikam` …), `photos.root`,
   `photos.favourite_min_rating`, `images.converter`. (`photos.library` already exists.)
6. Tests: `tests/` (stdlib unittest) already covers the core on both platforms; add a tiny synthetic library fixture per
   backend and CLI tests for sync → link → thumbnail. Run the macOS-specific
   tests only on macOS.

**Exit criterion:** macOS behaviour identical (same `photos` rows, same thumbnails, same sandbox result), verified by
syncing into a scratch database and diffing.

### Phase 2 — schema change (shared data model; the next free version — v9 at the time of writing, since v6–v8 went to groups, requirements and wear links)
- Add `photos.source` (e.g. `apple-photos`, `folder:/path`, `digikam`) and keep `photos.uuid` as an **opaque id string**
  defined by the source; `photo_links.uuid` keeps pointing at it. Existing rows migrate as `source='apple-photos'`.
- Rename the routes' parameter conceptually from "uuid" to "photo id" (URLs can stay `/thumb/<id>`; ids must be URL-safe —
  hash-based ids are).
- `photos.original_rel` becomes "path relative to the source root".
- Pre-upgrade backup happens automatically (existing behaviour).

### Phase 3 — Linux backends and launcher
- `platforms/folder.py`: walk `photos.root`; album = relative directory path (same `/`-joined form as today, `∕` escaping
  kept); keywords + rating + date from XMP/EXIF (exiftool if present, else Pillow EXIF only); id = SHA-1 of file content
  (cache by (path, size, mtime) so rescans are fast); videos indexed but not thumbnailed unless `ffmpeg` exists.
- `platforms/digikam.py` (optional): read `digikam4.db` (albums, tags, ratings) read-only, same as Apple: copy then open.
- `wardrobe.sh` launcher + `wardrobe.desktop`; Linux sandbox via `systemd-run --user` properties (preferred when systemd is
  present) or `bwrap`; `test-sandbox.sh` equivalent.
- Thumbnail generation with Pillow (+ `pillow-heif`) into `database/cache/thumbs/`.

### Phase 4 — docs, packaging, CI
- A user-facing `README.md` (install, first run, choosing a backend) — STRATEGY.md stays the agent/maintainer guide.
- Platform notes in STRATEGY.md sections that differ.
- CI: Linux job runs the folder backend + core tests on a fixture library; macOS job (if available) runs the Apple tests.

### Phase 5 — nice to have
- Immich / PhotoPrism backends (HTTP API, token in `settings.json`… or better, the system keyring).
- inotify (Linux) / FSEvents (macOS) auto-rescan.

---

## 4. Data & compatibility notes

- **Catalog databases are per-install by default.** A Linux user starts with an empty catalog and their own photo source;
  they never need an Apple id.
- **Mixed sources** (same catalog used on both platforms): photo links made on one platform point at ids the other can't
  resolve. Options if ever needed: content-hash ids on both sides (Apple backend would hash originals — slow first sync),
  or a mapping table `photo_aliases(source, id, content_hash)`. Not planned unless asked.
- **Dumps / backups** are already platform-neutral text SQL; restoring on Linux works once the photo-source schema change exists, but Apple
  photo ids in old dumps will simply show as "no preview" there.
- **Line endings / encodings:** all files UTF-8, LF. Album paths keep the `∕` (U+2215) escape for `/` inside names on
  every backend.

---

## 5. Open questions

- Which photo managers do the intended Linux users actually use? (Changes Phase 3 priority.)
- Is a sandbox required on Linux, or optional? (Desktop distros vary: systemd user units are common; bubblewrap is
  usually installed with Flatpak.)
- Should the app be installable (`pipx install …`) or stay "clone and run"?

---

## 6. Cross-platform log

Add an entry whenever work on one platform touches shared code/data/behaviour, or when you learn something the other side
needs to know. Newest first. Tag the direction: **[mac→linux]** = done on macOS, matters for Linux; **[linux→mac]** = done
on Linux, matters for macOS; **[both]** = shared change.

| Date | Tag | Change / finding | Impact on the other platform | Follow-up |
|------|-----|------------------|------------------------------|-----------|
| 2026-12-29 | [both] | Test suite in `tests/` (stdlib unittest; scratch catalogs only). Passes on macOS (Python 3.9 and 3.15) and Linux (3.10). | Run it on both before committing; the Photos sync itself still has no test (needs a fixture library). | Phase 1 step 6 |
| 2026-12-29 | [both] | Library code raises `DomainError`/`SchemaTooNew` instead of exiting; `photos_lib()` honours `photos.library` and an exclusive `WARDROBE_PHOTOS_LIB`; no Photos library = thumbnails/sync off with a warning, everything else works. | A Linux install without Photos already starts cleanly. | — |
| 2026-12-29 | [both] | Server answers only its own `localhost:<port>` / `127.0.0.1:<port>` Host and Origin. | Applies as-is on Linux; a Linux sandbox still needs its own launcher. | Inventory #12 |
| 2026-12-28 | [both] | Schema upgrades: copy before upgrading, one transaction per step, auto-init, too-new catalogs refused (schema v6–v8 since: groups, requirements, wear links). | Platform-neutral; the planned photo-source change will be the next free version. | Phase 2 |
| 2026-12-28 | [mac→linux] | Server sandbox added (`wardrobe.sb`, `Wardrobe.command`, startup probe, `test-sandbox.sh`). Verified on macOS 2026-12-28: all 10 `test-sandbox.sh` checks pass. | Linux needs its own launcher + profile with the same contract (writes: data + temp; network: localhost) and the same 10 checks. The probe in `serve.py` is shared. | Inventory #12 |
| 2026-12-28 | [mac→linux] | Personal defaults moved to `database/settings.json` (`photos.primary_album_prefixes`, `photos.default_open_folders`). | Settings mechanism is shared and already portable; new backend keys go in the same file. | Phase 1 step 5 |
| 2026-12-27 | [mac→linux] | Every album membership indexed (`photo_albums`, schema v4); album paths use `∕` for `/` inside names. | Folder/digiKam backends must emit the same path form and fill `photo_albums`. | Phase 3 |
