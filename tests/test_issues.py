"""Issues for groups and requirements."""
from tests.support import CatalogTest, W, S


class IssueTest(CatalogTest):
    def setUp(self):
        super().setUp()
        self.suit, self.forms, self.pads, self.pads2 = self.items("implant suit", "breast forms", "hip pads", "other pads")
        self.o = self.outfit("Doll"); self.slot(self.o, "base", self.suit)

    def test_gone_requirement(self):
        S.item_require(self.c, {}, {"ref": self.forms}, self.suit)
        self.assertEqual(self.issues("gone-required"), [])
        W.log_event(self.c, self.forms, "lost")
        (x,) = self.issues("gone-required"); self.assertEqual(x["outfit_id"], self.o)

    def test_group_requirement_and_empty_group(self):
        g = S.groups_create(self.c, {}, {"name": "pads", "members": [self.pads, self.pads2], "default_item": self.pads})["id"]
        S.item_require(self.c, {}, {"ref": g}, self.suit)
        self.assertEqual([q["piece"] for q in W.expand_requires(self.c, self.suit)], [self.pads])
        W.log_event(self.c, self.pads, "retired")
        self.assertEqual([q["piece"] for q in W.expand_requires(self.c, self.suit)], [self.pads2])
        self.assertEqual(len(self.issues("group-default-gone")), 1)
        W.log_event(self.c, self.pads2, "sold")
        self.assertEqual(len(self.issues("gone-required")), 1)

    def test_requirement_loops_refused(self):
        S.item_require(self.c, {}, {"ref": self.forms}, self.suit)
        with self.assertRaises(S.HTTPError): S.item_require(self.c, {}, {"ref": self.suit}, self.forms)

    def test_group_used_in_includes_inheriting_variants(self):
        g = S.groups_create(self.c, {}, {"name": "suits", "members": [self.suit]})["id"]
        b = self.outfit("B"); self.slot(b, "base", group_id=g); v = self.outfit("V", b)
        self.assertEqual({o["id"] for o in S.group_get(self.c, {}, {}, g)["outfits"]}, {b, v})
