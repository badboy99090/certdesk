import json
import tempfile
import unittest
from pathlib import Path

import certdesk


class CertDeskBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        root = Path(self.tempdir.name)
        self.original_paths = (
            certdesk.DB_PATH,
            certdesk.VAULT,
            certdesk.CONFIG_PATH,
        )
        certdesk.DB_PATH = root / "certdesk.db"
        certdesk.VAULT = root / "vault"
        certdesk.CONFIG_PATH = root / "config.json"
        self.addCleanup(self.restore_paths)
        certdesk.init_db()
        self.client = certdesk.app.test_client()

    def restore_paths(self):
        certdesk.DB_PATH, certdesk.VAULT, certdesk.CONFIG_PATH = self.original_paths

    def product_count(self):
        connection = certdesk.db()
        try:
            return connection.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        finally:
            connection.close()

    def test_cross_origin_mutation_is_rejected(self):
        response = self.client.post(
            "/api/products",
            json={"name": "cross-origin"},
            headers={"Origin": "https://attacker.invalid"},
        )

        self.assertEqual(403, response.status_code)
        self.assertEqual(0, self.product_count())

    def test_json_mutation_requires_object_json(self):
        wrong_type = self.client.post(
            "/api/products", data='["not", "an", "object"]', content_type="application/json"
        )
        wrong_media = self.client.post(
            "/api/products", data=json.dumps({"name": "plain"}), content_type="text/plain"
        )

        self.assertEqual(400, wrong_type.status_code)
        self.assertEqual(415, wrong_media.status_code)
        self.assertEqual(0, self.product_count())

    def test_label_escapes_stored_svg_markup(self):
        connection = certdesk.db()
        try:
            product_id = connection.execute(
                "INSERT INTO products(name, model, profile_json) VALUES(?,?,?)",
                ("</text><script>alert(1)</script>", 'M&<"', "{}"),
            ).lastrowid
            connection.commit()
        finally:
            connection.close()

        response = self.client.get(f"/product/{product_id}/label.svg")
        body = response.get_data(as_text=True)

        self.assertEqual(200, response.status_code)
        self.assertNotIn("<script>", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn("M&amp;&lt;&quot;", body)

    def test_responses_have_defensive_browser_headers(self):
        response = self.client.get("/api/state")

        self.assertEqual("nosniff", response.headers["X-Content-Type-Options"])
        self.assertEqual("DENY", response.headers["X-Frame-Options"])
        self.assertEqual("no-store", response.headers["Cache-Control"])
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])


if __name__ == "__main__":
    unittest.main()
