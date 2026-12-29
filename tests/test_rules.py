"""The command line and the API apply the same rules (review finding 6)."""
import json
from tests.support import CatalogTest, W, S


class RuleTest(CatalogTest):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.cc = self.items("a", "b", "c")

    def row(self, sql, *p): return self.c.execute(sql, p).fetchone()

    def reopen(self): self.c.close(); self.c = W.db()

    def test_acquired_sets_owned_both_ways(self):
        self.c.execute("UPDATE items SET status='on_order'")
        self.cli("log", self.a, "acquired"); self.reopen()
        S.item_event(self.c, {}, {"kind": "acquired"}, self.b)
        self.assertEqual([r[0] for r in self.c.execute("SELECT status FROM items WHERE id IN (?,?)", (self.a, self.b))], ["owned", "owned"])

    def test_worn_deduped_both_ways(self):
        self.cli("log", self.a, "worn", "--date", "2027-01-01")
        r = self.cli("log", self.a, "worn", "--date", "2027-01-01", ok=False)
        self.assertNotEqual(r.returncode, 0); self.assertIn("already", r.stderr)

    def test_new_outfit_and_variant_defaults(self):
        o = self.cli("outfit", "new", "Look").stdout.strip(); self.reopen()
        self.assertEqual(self.row("SELECT status FROM outfits WHERE id=?", o)[0], "concept")
        self.c.execute("UPDATE outfits SET tags='club', character='K' WHERE id=?", (o,))
        v1 = self.cli("outfit", "variant", o, "v1").stdout.strip(); self.reopen()
        v2 = S.outfit_variant(self.c, {}, {"name": "v2"}, o)["id"]
        for v in (v1, v2): self.assertEqual(tuple(self.row("SELECT status, variant_of, tags, character FROM outfits WHERE id=?", v)), ("concept", o, "club", "K"))

    def test_group_membership_rules_both_ways(self):
        g1 = S.groups_create(self.c, {}, {"name": "one", "members": [self.a], "default_item": self.a})["id"]
        g2 = S.groups_create(self.c, {}, {"name": "two"})["id"]
        self.cli("group", "add", g2, self.a); self.reopen()                    # adding to a second group keeps the first
        self.assertEqual({g["id"] for g in W.groups_of(self.c, self.a)}, {g1, g2})
        self.assertEqual(self.row("SELECT default_item FROM item_groups WHERE id=?", g1)[0], self.a)
        self.cli("group", "remove", g1, self.a); self.reopen()                 # leaving a group clears only that default
        self.assertIsNone(self.row("SELECT default_item FROM item_groups WHERE id=?", g1)[0])
        self.assertEqual([g["id"] for g in W.groups_of(self.c, self.a)], [g2])
        S.group_member_add(self.c, {}, {"item_id": self.a}, g1); S.group_member_remove(self.c, {}, {}, g2, self.a)
        self.assertEqual([g["id"] for g in W.groups_of(self.c, self.a)], [g1])
        self.cli("set", self.a, f"groups={g1},{g2}"); self.reopen()
        self.assertEqual({g["id"] for g in W.groups_of(self.c, self.a)}, {g1, g2})
        self.cli("group", "remove", self.a); self.reopen()                     # remove W… = from every group
        self.assertEqual(W.groups_of(self.c, self.a), [])
        self.assertEqual(self.issues("group-default-gone"), [])

    def test_api_rejects_single_group_field(self):
        with self.assertRaises(S.HTTPError): S.item_patch(self.c, {}, {"group_id": "G001"}, self.a)

    def test_group_default_must_be_member(self):
        with self.assertRaises(W.DomainError): S.groups_create(self.c, {}, {"name": "x", "default_item": self.a})

    def test_fill_with_group_clears_parts_both_ways(self):
        g = S.groups_create(self.c, {}, {"name": "g", "members": [self.a]})["id"]
        o = self.outfit("O"); s1 = self.slot(o, "base", self.b, with_parts=self.cc, pinned=1); s2 = self.slot(o, "feet", self.b, with_parts=self.cc, pinned=1)
        self.cli("outfit", "fill", str(s1), g); self.reopen()
        S.slot_patch(self.c, {}, {"item_id": g}, s2)
        for sid in (s1, s2): self.assertEqual(tuple(self.row("SELECT item_id, group_id, with_parts, pinned FROM outfit_slots WHERE id=?", sid)), (None, g, None, 0))

    def test_cycles_refused_both_ways(self):
        o = self.outfit("O"); v = self.outfit("V", o)
        self.assertNotEqual(self.cli("set", o, f"variant_of={v}", ok=False).returncode, 0)
        with self.assertRaises(W.DomainError): S.outfit_patch(self.c, {}, {"variant_of": v}, o)
        self.assertNotEqual(self.cli("set", self.a, f"part_of={self.a}", ok=False).returncode, 0)
        S.item_patch(self.c, {}, {"part_of": self.a}, self.b)
        with self.assertRaises(W.DomainError): S.item_patch(self.c, {}, {"part_of": self.b}, self.a)

    def test_attrs_must_be_json_object(self):
        self.assertNotEqual(self.cli("set", self.a, "attrs=foo", ok=False).returncode, 0)
        with self.assertRaises(W.DomainError): S.item_patch(self.c, {}, {"attrs": "foo"}, self.b)
        self.cli("set", self.a, 'attrs={"eyes": "blue"}', "attrs.size=M"); self.reopen()
        self.assertEqual(json.loads(self.row("SELECT attrs FROM items WHERE id=?", self.a)[0]), {"eyes": "blue", "size": "M"})

    def test_bad_old_attrs_dont_break_the_item_page(self):
        self.c.execute("UPDATE items SET attrs='not json' WHERE id=?", (self.a,))
        self.assertIn("(unreadable)", S.item_get(self.c, {}, {}, self.a)["attrs"])

    def test_slot_fields_whitelisted(self):
        o = self.outfit("O"); sid = self.slot(o, "base", self.a)
        for bad in ({"outfit_id": "O999"}, {"base_slot_id": 5}):
            with self.assertRaises(W.DomainError): S.slot_patch(self.c, {}, bad, sid)
        S.slot_patch(self.c, {}, {"slot": "prop"}, sid)
        self.assertEqual(self.row("SELECT slot FROM outfit_slots WHERE id=?", sid)[0], "accessory")

    def test_maker_slugs_route_to_makers(self):
        self.c.execute("INSERT INTO makers(id,name) VALUES('wyu','Wyu')")
        self.assertIn('"Wyu"', self.cli("show", "wyu").stdout)

    def test_delete_item_cleans_references(self):
        o = self.outfit("O"); self.slot(o, "base", self.a, alternates=f"{self.b},{self.cc}")
        g = S.groups_create(self.c, {}, {"name": "g", "members": [self.b], "default_item": self.b})["id"]
        S.item_require(self.c, {}, {"ref": self.b}, self.cc)
        S.item_delete(self.c, {}, {}, self.b)
        self.assertEqual(self.row("SELECT alternates FROM outfit_slots")[0], self.cc)
        self.assertIsNone(self.row("SELECT default_item FROM item_groups WHERE id=?", g)[0])
        self.assertEqual(self.row("SELECT count(*) FROM item_requires")[0], 0)
