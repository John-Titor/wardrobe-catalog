-- Schema of a v5 catalog (structure only, no data): fixture for the upgrade tests.
BEGIN TRANSACTION;
CREATE TABLE events (         -- events, shoots, outings, trips
  id TEXT PRIMARY KEY,            -- E001..
  name TEXT NOT NULL,
  kind TEXT,                      -- event|shoot|outing|trip
  parent_id TEXT REFERENCES events(id),  -- nights/shoots within a trip
  start_date TEXT, end_date TEXT, location TEXT,
  dress_code TEXT, climate TEXT,
  luggage TEXT,                   -- JSON: bags with weight/volume limits (trips)
  photos_album TEXT, notes TEXT
);
CREATE TABLE item_events (    -- append-only ledger
  id INTEGER PRIMARY KEY,
  item_id TEXT NOT NULL REFERENCES items(id),
  date TEXT, kind TEXT NOT NULL,  -- ordered|received|acquired|worn|damaged|repaired|shined|lent|returned|sold|retired|note
  detail TEXT, event_id TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE items (
  id TEXT PRIMARY KEY,            -- W001.. short enough to write on a storage bag
  name TEXT NOT NULL,
  category TEXT,                  -- see CATEGORIES in wardrobe.py
  subcategory TEXT,
  status TEXT DEFAULT 'owned',    -- owned|on_order|wishlist|lent|sold|retired|lost|unknown
  maker_id TEXT REFERENCES makers(id),
  maker_ref TEXT,                 -- order folder / order number
  colours TEXT, material TEXT,    -- latex|pvc|silicone|fabric|leather|resin|mixed...
  gauge_mm REAL, finish TEXT,     -- chlorinated|unchlorinated|metallic|translucent|...
  size_notes TEXT,
  fit_config TEXT,                -- the body/sizing configuration it was made for
  condition TEXT,                 -- new|good|worn|repaired|damaged|unusable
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
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
, part_of TEXT REFERENCES items(id), part_role TEXT, maker_note TEXT);
CREATE TABLE makers (
  id TEXT PRIMARY KEY,            -- slug, e.g. 'examplemaker'
  name TEXT NOT NULL,
  specialty TEXT,                 -- catsuits, kig masks, boots...
  country TEXT, url TEXT,
  lead_time_weeks REAL,
  order_folder TEXT,              -- e.g. ~/Documents/orders/examplemaker
  notes TEXT
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE outfit_slots (
  id INTEGER PRIMARY KEY,
  outfit_id TEXT NOT NULL REFERENCES outfits(id),
  slot TEXT NOT NULL,             -- base|underlayer|shaping|padding|dress|top|bottom|outer|hands|legs|feet|head|face|wig|ears|neck|accessory|prop|tech
  item_id TEXT REFERENCES items(id),   -- NULL = gap
  want TEXT,                      -- description when item_id is NULL (the gap)
  required INTEGER DEFAULT 1,
  alternates TEXT,                -- comma list of item ids that can substitute
  notes TEXT
, base_slot_id INTEGER, removed INTEGER DEFAULT 0, with_parts TEXT);
CREATE TABLE outfits (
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
  notes TEXT,
  needs_review INTEGER DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
, variant_of TEXT REFERENCES outfits(id));
CREATE TABLE photo_albums (uuid TEXT NOT NULL, album TEXT NOT NULL, PRIMARY KEY (uuid, album));
CREATE TABLE photo_links (
  uuid TEXT REFERENCES photos(uuid),
  target_type TEXT NOT NULL,      -- item|outfit|event
  target_id TEXT NOT NULL,
  role TEXT DEFAULT 'ref', crop TEXT,        -- ref|hero|detail|damage
  PRIMARY KEY (uuid, target_type, target_id)
);
CREATE TABLE photos (         -- read-only index of Photos.app assets
  uuid TEXT PRIMARY KEY,
  album TEXT,                     -- primary album path
  taken TEXT, filename TEXT, kind TEXT, keywords TEXT,
  original_rel TEXT, derivative_rel TEXT,  -- relative to the .photoslibrary
  favorite INTEGER
);
CREATE TABLE wears (          -- what was actually worn, and how it went
  id INTEGER PRIMARY KEY,
  outfit_id TEXT REFERENCES outfits(id),
  event_id TEXT REFERENCES events(id),
  date TEXT, items TEXT,          -- comma item ids actually worn (may differ from outfit)
  worked TEXT, failed TEXT, notes TEXT
);
CREATE INDEX ix_slots_outfit ON outfit_slots(outfit_id);
CREATE INDEX ix_slots_item ON outfit_slots(item_id);
CREATE INDEX ix_events_item ON item_events(item_id);
CREATE INDEX ix_photos_album ON photos(album);
CREATE INDEX ix_photo_albums_album ON photo_albums(album);
CREATE VIEW item_gaps AS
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
INSERT INTO meta VALUES('schema_version','5');
COMMIT;
