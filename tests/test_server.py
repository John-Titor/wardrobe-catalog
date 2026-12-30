"""The HTTP layer: host/origin checks (review finding 3) and request robustness."""
import http.client, json, threading
from tests.support import CatalogTest, S


class ServerTest(CatalogTest):
    def setUp(self):
        super().setUp(); self.c.commit()
        self.srv = S.Server(("127.0.0.1", 0), S.H); self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); super().tearDown()

    def req(self, method, path, body=None, host=None, origin=None, raw=None):
        h = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": host or f"localhost:{self.port}"}
        if origin: headers["Origin"] = origin
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None: headers["Content-Type"] = "application/json"
        h.request(method, path, body=data, headers=headers)
        r = h.getresponse(); out = (r.status, r.read()); h.close(); return out

    def test_own_host_ok(self):
        self.assertEqual(self.req("GET", "/api/meta")[0], 200)
        self.assertEqual(self.req("GET", "/api/meta", host=f"127.0.0.1:{self.port}")[0], 200)

    def test_foreign_host_refused(self):          # DNS rebinding
        for path in ("/api/items", "/", "/photo/00000000-0000-0000-0000-000000000000"):
            self.assertEqual(self.req("GET", path, host=f"rebind.example:{self.port}")[0], 421, path)

    def test_writes_only_from_this_origin(self):
        mine = f"http://localhost:{self.port}"
        self.assertEqual(self.req("POST", "/api/items", {"names": ["x"]}, origin=mine)[0], 200)
        self.assertEqual(self.req("POST", "/api/items", {"names": ["x"]}, origin="http://localhost:3000")[0], 403)
        self.assertEqual(self.req("POST", "/api/items", {"names": ["x"]})[0], 200)          # non-browser client

    def test_bad_bodies_get_400(self):
        self.assertEqual(self.req("POST", "/api/items", raw=b"{nope")[0], 400)
        self.assertEqual(self.req("POST", "/api/items", raw=b"[1,2]")[0], 400)

    def test_dropped_connections_are_quiet_real_errors_are_not(self):
        import contextlib, io
        for exc, quiet in ((ConnectionResetError(54, "Connection reset by peer"), True), (BrokenPipeError(), True), (ValueError("boom"), False)):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                try: raise exc
                except Exception: self.srv.handle_error(None, ("127.0.0.1", 1))
            self.assertEqual(err.getvalue() == "", quiet, type(exc).__name__)

    def test_domain_errors_are_400_and_server_survives(self):
        self.assertEqual(self.req("POST", "/api/photos/sync", {})[0], 400)          # no Photos library in tests
        self.assertEqual(self.req("PATCH", "/api/items/W001", {"part_of": "W999"})[0], 400)
        self.assertEqual(self.req("GET", "/api/meta")[0], 200)
