"""Clustering: no chaining, method labels, per-page folders, stemming."""
import unittest

try:
    from . import helpers as H
except ImportError:
    import helpers as H

import cluster_queries
import tmg_common as C


class Clustering(unittest.TestCase):
    def test_stem_and_normalize(self):
        self.assertEqual(C.stem("tools"), "tool")
        self.assertEqual(C.stem("strategies"), "strategy")
        self.assertEqual(C.stem("setting"), "set")
        self.assertEqual(C.stem("boxes"), "box")
        self.assertEqual(C.normalize_query("The Best SEO-Tools!"), "best seo tools")
        self.assertEqual(C.stem_key("SEO tools"), C.stem_key("seo tool"))

    def test_url_sharing_does_not_chain(self):
        d = H.tmpdir()
        csv = H.write(f"{d}/pairs.csv", "query,page,clicks,impressions,position\n"
                      "alpha,https://ex.test/u1,5,100,5\n"
                      "beta,https://ex.test/u1,2,40,6\nbeta,https://ex.test/u2,2,40,6\n"
                      "gamma,https://ex.test/u2,1,50,7\n")
        code, out, err = H.run_main(cluster_queries, ["--gsc", csv, "--quiet"])
        self.assertEqual(code, 0, err)
        import json
        data = json.loads(out)
        groups = {c["lead"]: [m["query"] for m in c["members"]] for c in data["clusters"]}
        self.assertEqual(groups["alpha"], ["alpha", "beta"])  # beta shares u1 with the lead
        self.assertEqual(groups["gamma"], ["gamma"])           # gamma only shares with beta, not the lead

    def test_shared_results_does_not_chain(self):
        d = H.tmpdir()
        rows = "\n".join(f"{q},1,{200 - i * 10},5" for i, q in enumerate(
            ["smtp relay", "smtp relay service", "smtp server", "mail merge", "mail merge word"]))
        csv = H.write(f"{d}/q.csv", "query,clicks,impressions,position\n" + rows + "\n")
        code, out, err = H.run_main(cluster_queries, ["--gsc", csv, "--serp-json", str(H.FIX / "serp.json")])
        self.assertEqual(code, 0, err)
        import json
        data = json.loads(out)
        groups = {c["lead"]: [m["query"] for m in c["members"]] for c in data["clusters"]}
        self.assertEqual(groups["smtp relay"], ["smtp relay", "smtp relay service"])
        self.assertIn("smtp server", groups)
        self.assertEqual(groups["mail merge"], ["mail merge", "mail merge word"])
        self.assertTrue(all(c["method"] == "shared-results" for c in data["clusters"]))
        self.assertIn("SERP file", err)  # unmatched SERP queries are reported

    def test_wording_method_on_ui_export(self):
        code, out, err = H.run_main(cluster_queries, ["--gsc", str(H.FIX / "gsc_queries_only.csv"),
                                                      "--brand", "postlark"])
        self.assertEqual(code, 0, err)
        import json
        data = json.loads(out)
        self.assertIn("wording-based", err)
        self.assertFalse(data["has_page_pairs"])
        for c in data["clusters"]:
            self.assertEqual(c["method"], "wording")
            self.assertEqual(c["confidence"], "low")
            self.assertEqual(c["urls"], [])  # no competing-page data without pages
        spf = next(c for c in data["clusters"] if c["lead"] == "spf record")
        self.assertIn("spf record example", [m["query"] for m in spf["members"]])

    def test_gsc_dir_filename_gives_page(self):
        code, out, err = H.run_main(cluster_queries, ["--gsc-dir", str(H.FIX / "gsc_dir"),
                                                      "--site", "https://example.com", "--brand", "postlark"])
        self.assertEqual(code, 0, err)
        import json
        data = json.loads(out)
        self.assertEqual(data["site_host"], "example.com")
        spf = next(c for c in data["clusters"] if c["lead"] == "spf record")
        self.assertEqual({u["url"] for u in spf["urls"]},
                         {"https://example.com/spf-guide/", "https://example.com/spf-record-setup/"})

    def test_intent_patterns(self):
        self.assertEqual(C.intent_of("best crm for startups")[0], "commercial")
        self.assertEqual(C.intent_of("hubspot pricing")[0], "transactional")
        self.assertEqual(C.intent_of("how to write a brief")[0], "informational")
        self.assertEqual(C.intent_of("crm")[0], "unclear")
        self.assertEqual(C.intent_of("acme login", ["acme"])[0], "navigational")


if __name__ == "__main__":
    unittest.main()
