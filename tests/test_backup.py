"""Dumps, restore and git snapshots."""
import os, shutil, subprocess, unittest
from tests.support import CatalogTest, W, S, use_data


class BackupTest(CatalogTest):
    def test_restore_round_trip_keeps_photo_links_usable(self):
        a, b = self.items("a", "b")
        self.c.execute("INSERT INTO photos(uuid, kind) VALUES('11111111-1111-1111-1111-111111111111','photo')")
        self.c.execute("INSERT INTO photo_links(uuid,target_type,target_id,role) VALUES('11111111-1111-1111-1111-111111111111','item',?,'hero')", (b,))
        self.c.commit(); W.dump(self.c)
        out, v = W.restore(W.DUMP, os.path.join(self.data, "restored.db"))
        self.assertEqual(int(v), W.SCHEMA_VERSION)
        self.c.close(); d2 = os.path.join(self.data, "r"); os.makedirs(d2); shutil.copy(out, os.path.join(d2, "wardrobe.db")); use_data(d2)
        self.c = W.db()
        W.merge_items(self.c, a, b)                     # used to fail: photo_links → photos rows missing after restore
        self.assertEqual(self.c.execute("SELECT target_id FROM photo_links").fetchone()[0], a)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_backup_commits_data_changes_only(self):
        g = lambda *a: subprocess.run(["git", "-C", self.data, *a], capture_output=True, text=True, check=True)
        g("init", "-q"); g("config", "user.email", "t@example.invalid"); g("config", "user.name", "test")
        a, = self.items("a"); self.c.commit()
        self.assertTrue(W.backup(self.c, "first"))
        self.assertIsNone(W.backup(self.c, "nothing changed"))
        self.c.execute("UPDATE items SET notes=? WHERE id=?", ("line one\n-- a line that looks like a header comment", a)); self.c.commit()
        self.assertTrue(W.backup(self.c, "notes edited"))                 # used to be mistaken for a header-only change
