"""audit_links on hand-built inputs: stuffing thresholds and link-sentence limits."""
import json
import unittest
from pathlib import Path

try:
    from . import helpers as H
except ImportError:
    import helpers as H

import audit_links
import crawl_site

S = "https://ex.test"


def page(path, h1, paragraphs=(), links=(), inlinks=()):
    return {"url": S + path, "status": 200, "title": h1, "h1": h1, "h2s": [], "indexable": True, "word_count": 100,
            "paragraphs": list(paragraphs), "uncrawlable": [],
            "out_links": [{"href": S + t, "anchor": a, "body": True, "rel": "", "image_no_alt": False} for t, a in links],
            "inlinks": [{"from": S + f, "anchor": a, "body": True} for f, a in inlinks]}


def row(i, lead, path):
    return {"cluster_id": i, "lead": lead, "page": S + path}


def run(site, mp, hierarchy=None):
    d = Path(H.tmpdir())
    (d / "site.json").write_text(json.dumps(site))
    (d / "map.json").write_text(json.dumps(mp))
    argv = ["--site", str(d / "site.json"), "--map", str(d / "map.json")]
    if hierarchy:
        (d / "h.json").write_text(json.dumps(hierarchy))
        argv += ["--hierarchy", str(d / "h.json")]
    code, out, err = H.run_main(audit_links, argv)
    assert code == 0, err
    return json.loads(out)


class Stuffing(unittest.TestCase):
    def test_six_of_six_flagged_three_never(self):
        pages = [page("/t/", "Seo audit", inlinks=[(f"/s{i}/", "seo audit") for i in range(6)]),
                 page("/k/", "Keyword research", inlinks=[(f"/s{i}/", "keyword research") for i in range(3)])]
        for i in range(6):
            links = [("/t/", "seo audit")] + ([("/k/", "keyword research")] if i < 3 else [])
            pages.append(page(f"/s{i}/", f"Source {i}", links=links, inlinks=[("/t/", "x")]))
        out = run({"start": S + "/", "discovery": True, "skipped_cap": 0, "pages": pages},
                  {"rows": [row(1, "seo audit", "/t/"), row(2, "keyword research", "/k/")]})
        stuffed = [a for a in out["anchors"] if a["issue"] == "stuffed"]
        self.assertEqual(len(stuffed), 6)
        self.assertTrue(all(a["target"] == S + "/t/" for a in stuffed))


class Candidates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hub = page("/hub/", "Hub", paragraphs=[
            "Learn the alpha topic and the beta topic here.", "The gamma topic matters.",
            "The delta topic too.", "The epsilon topic as well."], inlinks=[("/w/", "hub")])
        pages = [hub] + [page(f"/{x}/", f"{x.capitalize()} topic") for x in ("alpha", "beta", "gamma", "delta", "epsilon")]
        pages.append(page("/y/", "Page y", paragraphs=["Read about the zeta topic."], links=[("/zeta/", "zeta")]))
        pages.append(page("/w/", "Page w", paragraphs=["More on the zeta topic soon."], links=[("/hub/", "hub")]))
        pages.append(page("/zeta/", "Zeta topic", inlinks=[("/y/", "zeta")]))
        rows = [row(i, f"{x} topic", f"/{x}/") for i, x in enumerate(("alpha", "beta", "gamma", "delta", "epsilon", "zeta"), 1)]
        cls.out = run({"start": S + "/", "discovery": True, "skipped_cap": 0, "pages": pages}, {"rows": rows})
        cls.c = cls.out["link_candidates"]

    def test_three_per_source_one_per_paragraph(self):
        from_hub = [x for x in self.c if x.get("source") == S + "/hub/" and not x.get("no_natural_spot")]
        self.assertEqual(len(from_hub), 3)
        self.assertEqual(len({x["sentence"] for x in from_hub}), 3)
        none = {x["target"] for x in self.c if x.get("no_natural_spot")}
        self.assertIn(S + "/beta/", none)     # its only paragraph was already used
        self.assertIn(S + "/epsilon/", none)  # the hub already gave three

    def test_existing_link_not_suggested(self):
        z = [x for x in self.c if x.get("target") == S + "/zeta/" and not x.get("no_natural_spot")]
        self.assertEqual([x["source"] for x in z], [S + "/w/"])

    def test_footer_text_never_a_source(self):
        d = Path(H.tmpdir())
        (d / "html").mkdir()
        (d / "html" / "a.html").write_text('<html><head><title>Alpha topic</title></head><body><main><h1>Alpha topic</h1>'
                                           '<p>Plain text.</p></main><footer><p>See the beta topic.</p></footer></body></html>')
        (d / "html" / "beta.html").write_text('<html><head><title>Beta topic</title></head><body><h1>Beta topic</h1></body></html>')
        code, out, err = H.run_main(crawl_site, ["--html-dir", str(d / "html"), "--site", S])
        self.assertEqual(code, 0, err)
        site = json.loads(out)
        site["discovery"] = True  # pretend it was a crawl so the orphan check runs
        res = run(site, {"rows": [row(1, "beta topic", "/beta/")]})
        beta = [x for x in res["link_candidates"] if x.get("target") == S + "/beta/"]
        self.assertTrue(beta and all(x.get("no_natural_spot") for x in beta))


if __name__ == "__main__":
    unittest.main()
