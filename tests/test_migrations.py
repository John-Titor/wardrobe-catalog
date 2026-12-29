"""Schema upgrades: every step from v1, fresh == upgraded, too-new refused, failed steps roll back."""
import os, sqlite3
from tests.support import CatalogTest, W, FIXTURES, use_data


def shape(c):
    """{table/view: sorted columns} plus index names — what a fresh and an upgraded catalog must agree on."""
    out = {n: sorted(r[1] for r in c.execute(f"PRAGMA table_info({n})"))
           for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'")}
    out["(indexes)"] = sorted(n for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"))
    return out


def v5_sql(): return W.read_text(os.path.join(FIXTURES, "schema_v5.sql"))


def v1_sql():
    """The v5 fixture with everything v2–v5 added taken back out."""
    s = v5_sql()
    for old, new in [("\n, part_of TEXT REFERENCES items(id), part_role TEXT, maker_note TEXT);", "\n);"),
                     ("\n, base_slot_id INTEGER, removed INTEGER DEFAULT 0, with_parts TEXT);", "\n);"),
                     ("\n, variant_of TEXT REFERENCES outfits(id));", "\n);"),
                     ("role TEXT DEFAULT 'ref', crop TEXT,", "role TEXT DEFAULT 'ref',"),
                     ("CREATE TABLE photo_albums (uuid TEXT NOT NULL, album TEXT NOT NULL, PRIMARY KEY (uuid, album));\n", ""),
                     ("CREATE INDEX ix_photo_albums_album ON photo_albums(album);\n", ""),
                     ("maker_id IS NULL AND coalesce(maker_note,'')=''", "maker_id IS NULL"),
                     ("VALUES('schema_version','5')", "VALUES('schema_version','1')")]:
        assert old in s, old
        s = s.replace(old, new)
    return s


class MigrationTest(CatalogTest):
    def fresh_shape(self): return shape(self.c)

    def old_catalog(self, sql):
        d = os.path.join(self.data, f"old{len(os.listdir(self.data))}"); os.makedirs(d)
        c = sqlite3.connect(os.path.join(d, "wardrobe.db")); c.executescript(sql); c.close()
        use_data(d); return d

    def test_fresh_catalog_needs_no_steps(self):
        self.assertEqual(int(W.schema_version(self.c)), W.SCHEMA_VERSION)
        self.assertEqual([v for v, needed, _ in W._migration_steps(self.c) if needed()], [])

    def test_upgrade_from_v5_and_v1_matches_fresh(self):
        fresh = self.fresh_shape()
        for label, sql, v in (("v5", v5_sql(), 5), ("v1", v1_sql(), 1)):
            with self.subTest(label):
                d = self.old_catalog(sql)
                c = W.db()
                self.assertEqual(int(W.schema_version(c)), W.SCHEMA_VERSION)
                self.assertEqual(shape(c), fresh)
                self.assertTrue(os.path.exists(os.path.join(d, f"wardrobe-before-v{v}.db")))
                c.close(); use_data(self.data)

    def test_too_new_is_refused_untouched(self):
        self.c.execute("UPDATE meta SET value='99' WHERE key='schema_version'"); self.c.commit(); self.c.close()
        W._MIGRATED = False
        with self.assertRaises(W.SchemaTooNew): W.db()
        c = sqlite3.connect(W.DB); self.assertEqual(c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0], "99"); c.close()
        self.c = sqlite3.connect(W.DB)

    def test_failed_step_rolls_back_and_retry_resumes(self):
        self.old_catalog(v5_sql())
        real = W._migration_steps
        W._migration_steps = lambda c: [(v, n, d + ["THIS IS NOT SQL"] if v == 6 else d) for v, n, d in real(c)]
        try:
            with self.assertRaises(Exception): W.db()
        finally: W._migration_steps = real
        c = sqlite3.connect(W.DB)
        self.assertEqual(c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0], "5")
        self.assertNotIn("group_id", [r[1] for r in c.execute("PRAGMA table_info(items)")])
        c.close(); W._MIGRATED = False
        c = W.db(); self.assertEqual(int(W.schema_version(c)), W.SCHEMA_VERSION); c.close()
        use_data(self.data)
