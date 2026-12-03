"""Draft hubs: a page heads a group only when it is about the group, never through a generic word
("software") or a card list (blog index, related posts). Field test: a single product review was
drafted as the hub of four unrelated "... software" topics."""
import unittest

try:
    from . import helpers as H  # noqa: F401
except ImportError:  # run from inside tests/
    import helpers as H  # noqa: F401

import map_topics as M

S = "https://example.com"


def page(path, title, h1="", links=(), paragraphs=(), inlinks=0, in_p=None):
    extra = {} if in_p is None else {"in_paragraph": in_p}
    return {"url": S + path, "title": title, "h1": h1, "indexable": True, "paragraphs": list(paragraphs),
            "out_links": [dict({"href": S + h, "anchor": a, "body": True, "rel": ""}, **extra) for h, a in links],
            "inlinks": [{"from": S + f"/x{i}/", "body": True} for i in range(inlinks)]}


def rows(*pairs):
    return [{"cluster_id": i + 1, "lead": lead, "page": S + path, "flags": {}} for i, (lead, path) in enumerate(pairs)]


def hubs(site_pages, rs):
    site = M.SiteIndex({"start": S + "/", "pages": site_pages})
    return {p["hub_url"]: sorted(p["cluster_ids"]) for p in M.suggest_hierarchy(rs, site)["parents"]}


class HubChoice(unittest.TestCase):
    def test_generic_word_does_not_crown_a_review(self):
        rs = rows(("transcription software", "/transcription/"), ("webinar recording software", "/webinar/"),
                  ("book editing software", "/book-editing/"))
        pages = [page("/", "Home"), page("/transcription/", "Best transcription software"),
                 page("/webinar/", "Best webinar recording software"), page("/book-editing/", "Book editing software"),
                 page("/madgicx/", "Madgicx Review: AI Design Software | Site", h1="Madgicx Review: AI Design Software",
                      inlinks=40)]
        self.assertNotIn(S + "/madgicx/", hubs(pages, rs))

    def test_card_list_index_is_not_a_hub(self):
        rs = rows(("plagiarism checker", "/plagiarism/"), ("royalty free music", "/music/"),
                  ("podcast recording", "/podcast/"))
        cards = [("/plagiarism/", "AI Tools Dec 3 Best plagiarism checkers"), ("/music/", "AI Tools Dec 1 Royalty free music"),
                 ("/podcast/", "AI Tools Nov 29 Podcast recording software")]
        pages = [page("/", "Home"), page("/learn/", "Learn | Site", h1="Marketing insights", links=cards, inlinks=30),
                 page("/plagiarism/", "Plagiarism checker"), page("/music/", "Royalty free music"),
                 page("/podcast/", "Podcast recording")]
        self.assertNotIn(S + "/learn/", hubs(pages, rs))

    def test_page_linking_from_its_text_is_still_a_hub(self):
        rs = rows(("spf record", "/spf/"), ("dkim setup", "/dkim/"), ("bounce rate", "/bounce/"))
        text = ["Getting into the inbox starts with authentication. Begin with our SPF record guide, then set up DKIM.",
                "If messages bounce, read how to fix a high bounce rate before you send again."]
        pages = [page("/", "Home"),
                 page("/deliverability/", "Email deliverability", links=[("/spf/", "SPF record guide"), ("/dkim/", "set up DKIM"),
                                                                       ("/bounce/", "how to fix a high bounce rate")],
                      paragraphs=text, inlinks=5),
                 page("/spf/", "SPF record", links=[("/deliverability/", "deliverability")]),
                 page("/dkim/", "DKIM setup"), page("/bounce/", "Bounce rate")]
        self.assertEqual(hubs(pages, rs).get(S + "/deliverability/"), [1, 2, 3])

    def test_parser_flag_beats_anchor_guessing(self):
        rs = rows(("spf record", "/spf/"), ("dkim setup", "/dkim/"))
        links = [("/spf/", "SPF record"), ("/dkim/", "DKIM setup")]
        short = page("/deliverability/", "Email deliverability", links=links, in_p=True, inlinks=5,
                     paragraphs=["Start with an SPF record.", "Next, complete DKIM setup."])
        self.assertEqual(hubs([page("/", "Home"), short], rs).get(S + "/deliverability/"), [1, 2])
        cards = page("/learn/", "Marketing insights", links=links, in_p=False, inlinks=30,
                     paragraphs=["SPF records and DKIM setup are discussed throughout our documentation."])
        self.assertNotIn(S + "/learn/", hubs([page("/", "Home"), cards], rs))


if __name__ == "__main__":
    unittest.main()
