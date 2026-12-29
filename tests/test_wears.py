"""Wears, 'worn' history entries and orphan wears (review findings 4 and 5)."""
from tests.support import CatalogTest, W, S


class WearTest(CatalogTest):
    def setUp(self):
        super().setUp()
        self.suit, self.boots, self.dress = self.items("suit", "boots", "dress")
        self.ev = S.events_create(self.c, {}, {"name": "Night out"})["id"]
        self.a = self.outfit("A"); self.slot(self.a, "base", self.suit); self.slot(self.a, "feet", self.boots)
        self.b = self.outfit("B"); self.slot(self.b, "dress", self.dress); self.slot(self.b, "feet", self.boots)

    def worn(self, item=None):
        q = "SELECT item_id, date, event_id, wear_id FROM item_events WHERE kind='worn'" + (" AND item_id=?" if item else "")
        return self.c.execute(q, (item,) if item else ()).fetchall()

    def wear(self, oid, date="2027-01-01", **kw):
        r = S.wear_create(self.c, {}, {"outfit_id": oid, "event_id": self.ev, "date": date, **kw})
        return r, self.c.execute("SELECT max(id) FROM wears").fetchone()[0]

    def test_relogging_doesnt_double(self):
        r1, _ = self.wear(self.a); r2, _ = self.wear(self.a)
        self.assertEqual(sorted(r1["logged"]), sorted([self.suit, self.boots]))
        self.assertEqual(r2["logged"], []); self.assertEqual(len(self.worn()), 2)

    def test_different_event_same_day_counts(self):
        self.wear(self.a)
        S.wear_create(self.c, {}, {"outfit_id": self.a, "date": "2027-01-01"})
        self.assertEqual(len(self.worn(self.boots)), 2)

    def test_manual_worn_duplicate_refused(self):
        self.wear(self.a)
        with self.assertRaises(S.HTTPError) as e:
            S.item_event(self.c, {}, {"kind": "worn", "date": "2027-01-01", "event_id": self.ev}, self.boots)
        self.assertEqual(e.exception.code, 409)

    def test_deleting_a_wear_keeps_entries_another_wear_shares(self):
        _, w1 = self.wear(self.a); _, w2 = self.wear(self.b)      # both outfits wore the boots that night
        S.wear_delete(self.c, {}, {"with_worn": True}, w1)
        self.assertEqual(sorted(r[0] for r in self.worn()), sorted([self.boots, self.dress]))
        self.assertEqual({r[3] for r in self.worn()}, {w2})          # the shared entry now belongs to the remaining wear
        self.assertEqual(self.worn(self.suit), [])                    # the suit was only in the deleted wear

    def test_plain_delete_keeps_history(self):
        _, w1 = self.wear(self.a)
        S.wear_delete(self.c, {}, {}, w1)
        self.assertEqual(len(self.worn()), 2)

    def test_orphan_wear_only_when_outfit_deleted(self):
        S.wear_create(self.c, {}, {"items": self.suit, "date": "2027-01-02"})       # ad-hoc, no outfit
        self.assertEqual(self.issues("orphan-wear"), [])
        _, w = self.wear(self.a)
        S.outfit_delete(self.c, {}, {}, self.a)
        (x,) = self.issues("orphan-wear")
        self.assertEqual(x["wear_id"], w); self.assertIn(self.a, x["text"])
        S.wear_patch(self.c, {}, {"outfit_id": self.b}, w)
        self.assertEqual(self.issues("orphan-wear"), [])

    def test_group_slot_wear_records_group_or_choice(self):
        g = S.groups_create(self.c, {}, {"name": "suits", "members": [self.suit]})["id"]
        o = self.outfit("G"); sid = self.slot(o, "base", group_id=g)
        self.assertEqual(W.wear_items(self.c, o), g)
        self.assertEqual(W.wear_items(self.c, o, {str(sid): self.suit}), self.suit)

    def test_requirements_are_worn_too(self):
        pads = self.items("pads")[0]
        S.item_require(self.c, {}, {"ref": pads}, self.suit)
        r, _ = self.wear(self.a)
        self.assertIn(pads, r["logged"])
