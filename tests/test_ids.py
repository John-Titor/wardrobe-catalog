"""Ids are never reused (review finding 2)."""
from tests.support import CatalogTest, W, S


class IdTest(CatalogTest):
    def test_items(self):
        a, b = self.items("a", "b")
        W.delete_item(self.c, b)
        self.assertEqual(self.items("c"), ["W003"])

    def test_outfits_events_groups(self):
        o = W.create_outfit(self.c, "o"); S.outfit_delete(self.c, {}, {}, o)
        self.assertEqual(W.create_outfit(self.c, "p"), "O002")
        e = S.events_create(self.c, {}, {"name": "e"})["id"]; S.event_delete(self.c, {}, {}, e)
        self.assertEqual(S.events_create(self.c, {}, {"name": "f"})["id"], "E002")
        g = S.groups_create(self.c, {}, {"name": "g"})["id"]; S.group_delete(self.c, {}, {}, g)
        self.assertEqual(S.groups_create(self.c, {}, {"name": "h"})["id"], "G002")

    def test_existing_catalog_without_mark(self):
        self.items("a", "b", "c")
        self.c.execute("DELETE FROM meta WHERE key='last_id_W'")
        self.assertEqual(self.items("d"), ["W004"])
