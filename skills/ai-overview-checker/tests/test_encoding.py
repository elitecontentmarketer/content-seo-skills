import os
import tempfile
import unittest

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from helpers import run_script, load  # noqa: E402
import aio_common as ac  # noqa: E402
from aio_common import AioError  # noqa: E402

GSC = "Query,Clicks,Impressions,CTR,Position\nwhy é matters,10,500,2%,3.1\nhow to write a brief,20,900,2.2%,4\n"


class TestEncodings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def write(self, name, data: bytes):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def test_utf16_and_cp1252_are_read(self):
        for name, data in (("u16.csv", GSC.encode("utf-16")), ("cp.csv", GSC.encode("cp1252")),
                           ("bom.csv", b"\xef\xbb\xbf" + GSC.encode("utf-8"))):
            p = self.write(name, data)
            rows = ac.read_gsc(p, need=("query",))
            self.assertEqual(rows[0]["query"], "why é matters", name)
            out = os.path.join(self.tmp, name + ".json")
            r = run_script("aio_prepare.py", "--queries", p, "--out", out, "--min-impressions", "1")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_binary_file_fails_plainly(self):
        p = self.write("x.csv", b"\x00\x01\x02\xff\x00" * 50)
        for script, args in (("aio_prepare.py", ["--queries", p]), ("aio_likelihood.py", ["--queries", p]),
                             ("aio_pages.py", ["--pages", p])):
            r = run_script(script, *args)
            self.assertEqual(r.returncode, 1, script)
            self.assertNotIn("Traceback", r.stderr, script)
            self.assertIn("not UTF-8", r.stderr, script)

    def test_decimal_comma(self):
        p = self.write("eu.csv", "Query;Clicks;Impressions;CTR;Position\nwhy seo;12;1.234;1,0%;2,5\n".encode())
        row = ac.read_gsc(p)[0]
        self.assertEqual(row["position"], 2.5)
        self.assertAlmostEqual(row["ctr"], 0.01)
        self.assertEqual(row["impressions"], 1234)
        p = self.write("q.csv", 'query,clicks,impressions,ctr,position\nwhy seo,12,"1,234",1.0%,"2,5"\n'.encode())
        row = ac.read_gsc(p)[0]
        self.assertEqual((row["impressions"], row["position"]), (1234, 2.5))

    def test_unclosed_quote_fails(self):
        text = "query,clicks,impressions,ctr,position\n\"unterminated,1,2,3,4\n" + \
               "".join(f"why thing {i},1,200,1%,3\n" for i in range(20))
        p = self.write("bad.csv", text.encode())
        with self.assertRaises(AioError):
            ac.read_gsc(p)
        r = run_script("aio_prepare.py", "--queries", p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unclosed quote", r.stderr)

    def test_query_only_export_is_not_a_page_list(self):
        p = self.write("qo.csv", b"Top queries\nseo.com\nhow to blog\n")
        with self.assertRaises(AioError) as cm:
            ac.load_pages(p)
        self.assertIn("no pages", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
