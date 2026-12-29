"""A piece can be in several interchangeable groups (schema v9)."""
import os, sqlite3
from tests.support import CatalogTest, W, S, use_data
from tests.test_migrations import v5_sql


class GroupTest(CatalogTest):
    def setUp(self):
        super().setUp()
        self.suit, self.other, self.boots = self.items("black implant suit", "black suit", "boots")
        self.implant = S.groups_create(self.c, {}, {"name": "implant suits", "members": [self.suit], "default_item": self.suit})["id"]
        self.black = S.groups_create(self.c, {}, {"name": "black suits", "members": [self.suit, self.other], "default_item": self.other})["id"]

    def test_piece_in_two_groups_serves_both(self):
        o1 = self.outfit("Doll"); self.slot(o1, "base", group_id=self.implant)
        o2 = self.outfit("Night"); self.slot(o2, "base", group_id=self.black)
        self.assertEqual(W.group_pick(self.c, self.implant), self.suit)
        self.assertEqual(W.group_pick(self.c, self.black), self.other)
        self.assertEqual({u["outfit_id"] for u in W.outfit_uses(self.c)[self.suit]}, {o1, o2})
        self.assertEqual({r["id"] for r in S.outfits_list(self.c, {"item": self.suit}, {})}, {o1, o2})
        listed = {r["id"]: r for r in S.items_list(self.c, {}, {})}
        self.assertEqual(set(listed[self.suit]["group_ids"].split(",")), {self.implant, self.black})
        self.assertEqual({r["id"] for r in S.items_list(self.c, {"group": self.implant}, {})}, {self.suit})

    def test_candidate_offers_each_group(self):
        o = self.outfit("Look"); self.slot(o, "base", self.suit)
        (x,) = self.issues("group-candidate")
        self.assertEqual(set(x["group_ids"]), {self.implant, self.black})
        fixes = [f["label"] for i in S.issues(self.c, {}, {})["issues"] if i["kind"] == "group-candidate" for f in i["fixes"]]
        self.assertIn("Use group: any implant suits", fixes); self.assertIn("Use group: any black suits", fixes)
        slot = S.outfit_get(self.c, {}, {}, o)["slots"][0]
        self.assertEqual({g["id"] for g in slot["item_groups"]}, {self.implant, self.black})

    def test_leaving_one_group_keeps_the_other(self):
        S.group_member_remove(self.c, {}, {}, self.implant, self.suit)
        self.assertIsNone(self.c.execute("SELECT default_item FROM item_groups WHERE id=?", (self.implant,)).fetchone()[0])
        self.assertEqual([g["id"] for g in W.groups_of(self.c, self.suit)], [self.black])

    def test_delete_group_keeps_pieces_and_other_memberships(self):
        S.group_delete(self.c, {}, {}, self.implant)
        self.assertEqual([g["id"] for g in W.groups_of(self.c, self.suit)], [self.black])

    def test_merge_unions_memberships_and_delete_cleans_up(self):
        dup, = self.items("suit (dup)")
        S.group_member_add(self.c, {}, {"item_id": dup}, self.implant)
        W.merge_items(self.c, self.other, dup)
        self.assertEqual({g["id"] for g in W.groups_of(self.c, self.other)}, {self.implant, self.black})
        W.delete_item(self.c, self.suit)
        self.assertEqual(self.c.execute("SELECT count(*) FROM item_group_members WHERE item_id=?", (self.suit,)).fetchone()[0], 0)
        self.assertIsNone(self.c.execute("SELECT default_item FROM item_groups WHERE id=?", (self.implant,)).fetchone()[0])

    def test_requirement_cycle_through_a_shared_group(self):
        S.item_require(self.c, {}, {"ref": self.boots}, self.suit)
        with self.assertRaises(S.HTTPError): S.item_require(self.c, {}, {"ref": self.black}, self.boots)   # black suits include the suit

    def test_upgrade_moves_existing_membership(self):
        d = os.path.join(self.data, "v8"); os.makedirs(d)
        c = sqlite3.connect(os.path.join(d, "wardrobe.db")); c.executescript(v5_sql()); c.close()
        use_data(d)
        real = W._migration_steps
        W._migration_steps = lambda c: [x for x in real(c) if x[0] <= 8]          # bring it to v8 (one group per piece)
        try: c = W.db()
        finally: W._migration_steps = real
        c.execute("INSERT INTO item_groups(id,name) VALUES('G001','g')"); c.execute("INSERT INTO items(id,name,group_id) VALUES('W001','suit','G001')")
        c.commit(); c.close(); W._MIGRATED = False
        c = W.db()
        self.assertEqual(int(W.schema_version(c)), W.SCHEMA_VERSION)
        self.assertEqual([tuple(r) for r in c.execute("SELECT item_id, group_id FROM item_group_members")], [("W001", "G001")])
        self.assertIsNone(c.execute("SELECT group_id FROM items WHERE id='W001'").fetchone()[0])
        c.close(); use_data(self.data)
