"""Test helpers: every test gets its own scratch data folder and a fresh catalog. Nothing touches a real catalog."""
import os, shutil, sqlite3, subprocess, sys, tempfile, unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
_SCRATCH = tempfile.mkdtemp(prefix="wardrobe-tests-")
os.environ["WARDROBE_DATA"] = os.path.join(_SCRATCH, "import-time")   # before importing the app modules
os.environ["WARDROBE_PHOTOS_LIB"] = os.path.join(_SCRATCH, "no-photos-library")
import wardrobe as W   # noqa: E402
import serve as S      # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def use_data(folder):
    """Point the app at a data folder (both modules read W.DATA/W.DB/W.DUMP at call time)."""
    W.DATA, W.DB, W.DUMP = folder, os.path.join(folder, "wardrobe.db"), os.path.join(folder, "catalog.sql")
    W._MIGRATED = False
    S.CACHE = os.path.join(folder, "cache", "thumbs"); os.makedirs(S.CACHE, exist_ok=True)


class CatalogTest(unittest.TestCase):
    """A fresh, empty catalog per test, plus small builders."""

    def setUp(self):
        self.data = tempfile.mkdtemp(dir=_SCRATCH)
        use_data(self.data)
        self.c = W.db()

    def tearDown(self):
        self.c.close()
        shutil.rmtree(self.data, ignore_errors=True)

    # builders ---------------------------------------------------------------
    def items(self, *names):
        return [S.items_create(self.c, {}, {"names": [n]})[0]["id"] for n in names]

    def outfit(self, name, base=None):
        return W.create_variant(self.c, base, name) if base else W.create_outfit(self.c, name, "complete")

    def slot(self, oid, slot, item=None, **kw):
        cols = {"outfit_id": oid, "slot": slot, "item_id": item, **kw}
        return self.c.execute(f"INSERT INTO outfit_slots({','.join(cols)}) VALUES({','.join('?' * len(cols))})", tuple(cols.values())).lastrowid

    def live(self, oid):
        return sorted((s["slot"], s["item_id"] or s.get("group_id")) for s in W.live_slots(self.c, oid))

    def issues(self, kind):
        return [x for x in W.find_issues(self.c) if x["kind"] == kind]

    def cli(self, *args, ok=True):
        """Run the real command line against this test's data folder."""
        env = {**os.environ, "WARDROBE_DATA": self.data}
        self.c.commit()
        r = subprocess.run([sys.executable, os.path.join(APP, "wardrobe.py"), *args], capture_output=True, text=True, env=env, timeout=60)
        if ok: self.assertEqual(r.returncode, 0, r.stderr)
        return r
