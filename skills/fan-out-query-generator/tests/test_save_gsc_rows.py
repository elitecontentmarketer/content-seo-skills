import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import cli, tmpdir, write  # noqa: E402
from seokit import gsc  # noqa: E402


class SaveRowsTests(unittest.TestCase):
    def test_api_shape(self):
        d = tmpdir()
        j = write(d, "r.json", '{"rows": [{"keys": ["podcast transcription", "https://example.com/a/"], '
                               '"clicks": 3, "impressions": 120, "ctr": 0.025, "position": 7.1}]}')
        r = cli("save_gsc_rows.py", "--json", j, "--out", f"{d}/g.csv")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = gsc.read_rows(f"{d}/g.csv")
        self.assertEqual(rows[0]["page"], "https://example.com/a/")
        self.assertEqual(rows[0]["impressions"], 120)

    def test_bad_json(self):
        d = tmpdir()
        r = cli("save_gsc_rows.py", "--json", write(d, "r.json", "{oops"), "--out", f"{d}/g.csv")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_no_rows(self):
        d = tmpdir()
        r = cli("save_gsc_rows.py", "--json", write(d, "r.json", '{"rows": []}'), "--out", f"{d}/g.csv")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no data rows", r.stderr)


if __name__ == "__main__":
    unittest.main()
