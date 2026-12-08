import http.client
import io
import json
import threading
import unittest
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw

import server


def png(fg="#000000", bg="#ffffff", fmt="PNG"):
    img = Image.new("RGB", (120, 80), bg)
    ImageDraw.Draw(img).rectangle([30, 20, 90, 60], fill=fg)
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Content-Type": "application/octet-stream", **(headers or {})}
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_index_served_with_security_headers(self):
        r, body = self.req("GET", "/")
        self.assertEqual(r.status, 200)
        self.assertIn(b"Drop an image", body)
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")

    def test_unknown_and_traversal_paths_404(self):
        for p in ("/nope", "/../server.py", "/static/app.js", "/%2e%2e/server.py"):
            self.assertEqual(self.req("GET", p)[0].status, 404, p)

    def test_trace_returns_svg_with_options(self):
        r, body = self.req("POST", "/api/trace?color=%23ff0000&speckle=5", png())
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "image/svg+xml")
        path = ET.fromstring(body).find("{http://www.w3.org/2000/svg}path")
        self.assertEqual(path.get("fill"), "#ff0000")

    def test_multicolour_layers(self):
        img = Image.new("RGB", (120, 80), "white")
        d = ImageDraw.Draw(img)
        d.rectangle([10, 10, 60, 70], fill="#e01010")
        d.ellipse([70, 20, 110, 60], fill="#1030e0")
        buf = io.BytesIO()
        img.save(buf, "PNG")
        r, body = self.req("POST", "/api/trace?colors=2", buf.getvalue())
        self.assertEqual(r.status, 200)
        self.assertEqual(len(ET.fromstring(body).findall("{http://www.w3.org/2000/svg}path")), 2)

    def test_jpeg_accepted(self):
        self.assertEqual(self.req("POST", "/api/trace", png(fmt="JPEG"))[0].status, 200)

    def test_bad_options_rejected(self):
        for q in ("threshold=300", "threshold=-1", "threshold=abc", "color=red",
                  "color=%23fff%22%3E", "scale=9", "invert=maybe", "colors=0", "colors=9", "speckle=99999"):
            r, body = self.req("POST", f"/api/trace?{q}", png())
            self.assertEqual(r.status, 400, q)
            self.assertIn("error", json.loads(body))

    def test_garbage_and_wrong_format_rejected(self):
        self.assertEqual(self.req("POST", "/api/trace", b"not an image")[0].status, 422)
        buf = io.BytesIO()
        Image.new("RGB", (10, 10)).save(buf, "TIFF")
        self.assertEqual(self.req("POST", "/api/trace", buf.getvalue())[0].status, 415)

    def test_blank_image_gives_helpful_error(self):
        r, body = self.req("POST", "/api/trace?threshold=0", png(fg="#ffffff"))
        self.assertEqual(r.status, 422)
        self.assertIn("foreground", json.loads(body)["error"])

    def test_form_content_type_rejected(self):
        # Cross-site forms can only send simple types; refusing them blocks CSRF.
        r, _ = self.req("POST", "/api/trace", png(), {"Content-Type": "multipart/form-data"})
        self.assertEqual(r.status, 415)

    def test_oversized_upload_rejected_before_reading(self):
        r, _ = self.req("POST", "/api/trace", b"x",
                        {"Content-Length": str(server.MAX_UPLOAD_BYTES + 1)})
        self.assertEqual(r.status, 413)

    def test_foreign_host_rejected(self):
        # DNS-rebinding: an attacker domain resolving to 127.0.0.1.
        r, _ = self.req("GET", "/", headers={"Host": "evil.example"})
        self.assertEqual(r.status, 421)
        self.assertEqual(self.req("POST", "/api/trace", png(), {"Host": "evil.example"})[0].status, 421)

    def test_busy_server_sheds_load(self):
        held = [server.TRACE_SLOTS.acquire(blocking=False) for _ in range(2)]
        try:
            self.assertEqual(self.req("POST", "/api/trace", png())[0].status, 503)
        finally:
            for ok in held:
                if ok:
                    server.TRACE_SLOTS.release()


if __name__ == "__main__":
    unittest.main()
