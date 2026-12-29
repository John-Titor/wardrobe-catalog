"""Variants keep their swaps and removals when base rows change (review finding 1)."""
from tests.support import CatalogTest, W, S


class VariantTest(CatalogTest):
    def setUp(self):
        super().setUp()
        self.suit, self.boots, self.gloves, self.red = self.items("suit", "boots", "gloves", "red boots")
        # base → mid → leaf; the leaf drops the gloves and swaps the boots for red ones
        self.base = self.outfit("base")
        self.s_suit = self.slot(self.base, "base", self.suit)
        self.s_feet = self.slot(self.base, "feet", self.boots)
        self.s_hands = self.slot(self.base, "hands", self.gloves)
        self.mid = self.outfit("mid", self.base)
        self.leaf = self.outfit("leaf", self.mid)
        self.slot(self.leaf, "hands", base_slot_id=self.s_hands, removed=1)
        self.slot(self.leaf, "feet", self.red, base_slot_id=self.s_feet)
        self.want = [("base", self.suit), ("feet", self.red)]

    def customise_mid_hands(self):
        S.slot_create(self.c, {}, {"slot": "hands", "base_slot_id": self.s_hands, "item_id": self.gloves, "notes": "customised"}, self.mid)

    def test_start(self):
        self.assertEqual(self.live(self.leaf), self.want)

    def test_middle_customisation_keeps_leaf_changes(self):
        self.customise_mid_hands()
        self.assertEqual(self.live(self.leaf), self.want)

    def test_reverting_middle_customisation(self):
        self.customise_mid_hands()
        ov = self.c.execute("SELECT id FROM outfit_slots WHERE outfit_id=? AND base_slot_id IS NOT NULL", (self.mid,)).fetchone()[0]
        S.slot_delete(self.c, {}, {}, ov)
        self.assertEqual(self.live(self.leaf), self.want)

    def test_detach_middle(self):
        self.customise_mid_hands()
        W.detach_variant(self.c, self.mid)
        self.assertEqual(self.live(self.leaf), self.want)
        self.assertEqual(self.live(self.mid), [("base", self.suit), ("feet", self.boots), ("hands", self.gloves)])

    def test_delete_base_outfit(self):
        self.customise_mid_hands()
        S.outfit_delete(self.c, {}, {}, self.base)
        self.assertEqual(self.live(self.leaf), self.want)
        self.assertEqual(self.live(self.mid), [("base", self.suit), ("feet", self.boots), ("hands", self.gloves)])

    def test_delete_base_piece_turns_swap_into_addition_once(self):
        S.slot_delete(self.c, {}, {}, self.s_feet)
        self.assertEqual(self.live(self.leaf), self.want)
        self.assertEqual(self.live(self.base), [("base", self.suit), ("hands", self.gloves)])
        self.assertEqual(self.issues("stale-override"), [])

    def test_cli_unslot_repairs_too(self):
        self.cli("outfit", "unslot", str(self.s_feet))
        self.c.close(); self.c = W.db()
        self.assertEqual(self.live(self.leaf), self.want)

    def test_reparent_keeps_childrens_removals(self):
        x = self.outfit("X"); self.slot(x, "base", self.suit); xh = self.slot(x, "hands", self.gloves)
        xv = self.outfit("Xv", x); self.slot(xv, "hands", base_slot_id=xh, removed=1)
        p = self.outfit("P"); self.slot(p, "base", self.suit)
        S.outfit_patch(self.c, {}, {"variant_of": p}, x)
        self.assertEqual(self.live(x), [("base", self.suit), ("hands", self.gloves)])
        self.assertEqual(self.live(xv), [("base", self.suit)])

    def test_reparent_refuses_loops(self):
        with self.assertRaises(W.DomainError): S.outfit_patch(self.c, {}, {"variant_of": self.leaf}, self.base)

    def test_stale_override_is_reported_not_counted(self):
        self.c.execute("INSERT INTO outfit_slots(outfit_id,slot,item_id,base_slot_id) VALUES(?,?,?,?)", (self.leaf, "head", self.suit, 99999))
        self.assertEqual(self.live(self.leaf), self.want)
        (iss,) = self.issues("stale-override")
        fixes = [f["label"] for x in S.issues(self.c, {}, {})["issues"] if x["kind"] == "stale-override" for f in x["fixes"]]
        self.assertIn("Keep it as an addition", fixes)
        S.slot_patch(self.c, {}, {"base_slot_id": None}, iss["slot_id"])
        self.assertIn(("head", self.suit), self.live(self.leaf))

    def test_merge_dedupe_keeps_variants(self):
        # a duplicate of the boots sits in the base's feet slot too; merging it in must not orphan the leaf's swap
        dup = self.items("boots (dup)")[0]
        self.slot(self.base, "feet", dup)
        W.merge_items(self.c, self.boots, dup)
        self.assertEqual(self.live(self.leaf), self.want)
