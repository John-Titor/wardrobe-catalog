-- Wardrobe catalog schema. Stdlib sqlite3 only. Every non-key column is nullable:
-- partial records are normal; completeness is computed, never enforced.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS makers (
  id TEXT PRIMARY KEY,            -- slug, e.g. 'examplemaker'
  name TEXT NOT NULL,
  specialty TEXT,                 -- catsuits, kig masks, boots...
  country TEXT, url TEXT,
  lead_time_weeks REAL,
  order_folder TEXT,              -- where this maker's order records live (a local folder)
  notes TEXT
);

CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY,            -- W001.. short enough to write on a storage bag
  name TEXT NOT NULL,
  category TEXT,                  -- see CATEGORIES in wardrobe.py
  subcategory TEXT,
  status TEXT DEFAULT 'owned',    -- owned|on_order|wishlist|lent|sold|gifted|retired|lost|unknown
  maker_id TEXT REFERENCES makers(id),
  maker_ref TEXT,                 -- order folder / order number
  maker_note TEXT,                -- v5: maker answered without a maker record ("unknown", "one-off: Etsy seller")
  colours TEXT, material TEXT,    -- latex|pvc|silicone|fabric|leather|resin|mixed...
  gauge_mm REAL, finish TEXT,     -- chlorinated|unchlorinated|metallic|translucent|...
  size_notes TEXT,
  fit_config TEXT,                -- the body/sizing configuration it was made for (padding, forms, shaping)
  condition TEXT,                 -- new|good|worn|repaired|damaged|retired (discarded)|passed on (sold/gifted)
  storage_location TEXT,
  weight_g REAL, packed_volume_l REAL, packed_dims_cm TEXT,
  fragility INTEGER,              -- 1 robust .. 5 fails easily (travel risk)
  dressing_needs TEXT,            -- lube, chlorinated, helper, ~minutes
  care_notes TEXT,
  acquired_date TEXT, price REAL, currency TEXT,
  tags TEXT,                      -- comma list: aesthetics, colours, uses
  photos_album TEXT,              -- Photos album path for this piece, if any
  photos_keyword TEXT,            -- Photos keyword for this piece, if any
  attrs TEXT,                     -- JSON for category-specific extras (kig: character, eyes, case dims...)
  notes TEXT,
  needs_review INTEGER DEFAULT 0, -- 1 = machine-seeded guess, confirm with user
  part_of TEXT REFERENCES items(id),   -- v3: this item is a part/attachment/alternate faceplate of another item
  part_role TEXT,                      -- v3: attachment|faceplate|wig|eyes|ears|...
  group_id TEXT REFERENCES item_groups(id), -- v6–v8 only; unused since v9 (see item_group_members)
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS item_groups (     -- v6: interchangeable pieces (e.g. several black base-layer suits)
  id TEXT PRIMARY KEY,            -- G001..
  name TEXT NOT NULL,
  default_item TEXT REFERENCES items(id),  -- the usual pick, if any
  notes TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS item_group_members (  -- v9: a piece can be in several interchangeable groups
  item_id TEXT NOT NULL REFERENCES items(id),
  group_id TEXT NOT NULL REFERENCES item_groups(id),
  PRIMARY KEY (item_id, group_id)
);
CREATE INDEX IF NOT EXISTS ix_group_members_group ON item_group_members(group_id);

CREATE TABLE IF NOT EXISTS item_requires (   -- v7: hard dependencies (a suit's breast forms / hip pads…)
  item_id TEXT NOT NULL REFERENCES items(id),
  requires TEXT NOT NULL,         -- W… (that piece) or G… (any piece of that group)
  note TEXT,
  PRIMARY KEY (item_id, requires)
);
CREATE INDEX IF NOT EXISTS ix_requires_target ON item_requires(requires);

CREATE TABLE IF NOT EXISTS item_events (    -- append-only ledger
  id INTEGER PRIMARY KEY,
  item_id TEXT NOT NULL REFERENCES items(id),
  date TEXT, kind TEXT NOT NULL,  -- ordered|received|acquired|worn|damaged|repaired|shined|lent|returned|sold|retired|note
  detail TEXT, event_id TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  wear_id INTEGER                 -- v8: the wear that logged this 'worn' entry (shared entries pass to another wear on delete)
);

CREATE TABLE IF NOT EXISTS outfits (
  id TEXT PRIMARY KEY,            -- O001..
  name TEXT NOT NULL,
  status TEXT DEFAULT 'complete', -- concept|partial|complete|retired
  concept TEXT,                   -- the idea / look / character
  character TEXT,                 -- for cosplay
  tags TEXT,                      -- aesthetic & suitability (photoshoot, club, outdoor, dress-code...)
  fit_config TEXT,                -- padding/shaping config it needs
  dressing_minutes INTEGER, needs_helper INTEGER,
  max_hours REAL, heat_notes TEXT,
  rating INTEGER,                 -- user's 1-5
  source_album TEXT,              -- Photos album it was reconstructed from
  variant_of TEXT REFERENCES outfits(id),  -- v3: inherits the base outfit's pieces; own slot rows are additions or overrides
  notes TEXT,
  needs_review INTEGER DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS outfit_slots (
  id INTEGER PRIMARY KEY,
  outfit_id TEXT NOT NULL REFERENCES outfits(id),
  slot TEXT NOT NULL,             -- base|underlayer|shaping|padding|dress|top|bottom|outer|hands|legs|feet|head|face|wig|ears|neck|accessory|tech  (old 'prop' → accessory)
  item_id TEXT REFERENCES items(id),   -- NULL = gap
  want TEXT,                      -- description when item_id is NULL (the gap)
  required INTEGER DEFAULT 1,
  alternates TEXT,                -- comma list of item ids that can substitute
  notes TEXT,
  base_slot_id INTEGER,           -- v3 (variants): this row overrides that slot row of the base outfit
  removed INTEGER DEFAULT 0,      -- v3 (variants): 1 = the base row is dropped in this variant
  with_parts TEXT,                -- v3: comma list of the item's parts fitted for this look
  group_id TEXT REFERENCES item_groups(id),  -- v6: filled by any piece of this group (item_id NULL)
  pinned INTEGER DEFAULT 0        -- v6: this specific piece on purpose, even though it's in a group
);

CREATE TABLE IF NOT EXISTS events (         -- events, shoots, outings, trips
  id TEXT PRIMARY KEY,            -- E001..
  name TEXT NOT NULL,
  kind TEXT,                      -- event|shoot|outing|trip
  parent_id TEXT REFERENCES events(id),  -- nights/shoots within a trip
  start_date TEXT, end_date TEXT, location TEXT,
  dress_code TEXT, climate TEXT,
  luggage TEXT,                   -- JSON: bags with weight/volume limits (trips)
  photos_album TEXT, notes TEXT
);

CREATE TABLE IF NOT EXISTS wears (          -- what was actually worn, and how it went
  id INTEGER PRIMARY KEY,
  outfit_id TEXT REFERENCES outfits(id),
  event_id TEXT REFERENCES events(id),
  date TEXT, items TEXT,          -- comma item ids actually worn (may differ from outfit); a G… id = one of that group, unspecified
  worked TEXT, failed TEXT, notes TEXT,
  lost_outfit TEXT                -- v8: 'O013 name' when its outfit was deleted (Issues: re-attach or delete)
);

CREATE TABLE IF NOT EXISTS photos (         -- read-only index of Photos.app assets
  uuid TEXT PRIMARY KEY,
  album TEXT,                     -- primary album path (for display; see settings.json)
  taken TEXT, filename TEXT, kind TEXT, keywords TEXT,
  original_rel TEXT, derivative_rel TEXT,  -- relative to the .photoslibrary
  favorite INTEGER
);
CREATE TABLE IF NOT EXISTS photo_albums (      -- v4: every album each photo is in (photos.album is only the primary one)
  uuid TEXT NOT NULL, album TEXT NOT NULL, PRIMARY KEY (uuid, album)
);
CREATE INDEX IF NOT EXISTS ix_photo_albums_album ON photo_albums(album);

CREATE TABLE IF NOT EXISTS photo_links (
  uuid TEXT REFERENCES photos(uuid),
  target_type TEXT NOT NULL,      -- item|outfit|event
  target_id TEXT NOT NULL,
  role TEXT DEFAULT 'ref',        -- ref|hero|detail|damage
  crop TEXT,                      -- JSON [x,y,w,h] as 0-1 fractions; used when shown as a thumbnail (schema v2)
  PRIMARY KEY (uuid, target_type, target_id)
);

-- completeness: which core fields are still empty, per item
CREATE VIEW IF NOT EXISTS item_gaps AS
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
FROM items;

CREATE INDEX IF NOT EXISTS ix_slots_outfit ON outfit_slots(outfit_id);
CREATE INDEX IF NOT EXISTS ix_slots_item ON outfit_slots(item_id);
CREATE INDEX IF NOT EXISTS ix_events_item ON item_events(item_id);
CREATE INDEX IF NOT EXISTS ix_photos_album ON photos(album);
