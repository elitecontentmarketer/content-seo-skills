# Topical map rules

Numbered so the scripts and SKILL.md can point at them (`rule_refs` in map.json). Each rule says
whether it comes from Google's own documentation or is a practitioner convention. Conventions and
thresholds are adjustable; the report says so when it uses one.

Sources used below:

- [G-helpful] Google Search Central, "Creating helpful, reliable, people-first content":
  https://developers.google.com/search/docs/fundamentals/creating-helpful-content
- [G-links] Google Search Central, "Link best practices for Google":
  https://developers.google.com/search/docs/crawling-indexing/links-crawlable
- [G-starter] Google Search Central, "SEO Starter Guide":
  https://developers.google.com/search/docs/fundamentals/seo-starter-guide
- [G-spam] Google Search Central, "Spam policies for Google web search" (doorway abuse, keyword stuffing):
  https://developers.google.com/search/docs/essentials/spam-policies
- [G-dupes] Google Search Central, "How to specify a canonical URL" / consolidating duplicate URLs:
  https://developers.google.com/search/docs/crawling-indexing/consolidate-duplicate-urls
- [G-redirects] Google Search Central, "Redirects and Google Search":
  https://developers.google.com/search/docs/crawling-indexing/301-redirects
- [GSC-report] Search Console Help, "Performance report (Search results)":
  https://support.google.com/webmasters/answer/7576553
- [GSC-api] Search Console API, `searchanalytics.query` (rowLimit up to 25,000, `startRow` paging):
  https://developers.google.com/webmaster-tools/v1/searchanalytics/query
- [GSC-limits] Google Search Central blog, "A deep dive into Search Console performance data
  filtering and limits" (anonymised queries, top-rows behaviour), October 2022:
  https://developers.google.com/search/blog/2022/10/performance-data-deep-dive
- [G-diversity] Google SearchLiaison announcement of the site diversity change, 6 June 2019
  (usually no more than two top results from one site), as reported by Search Engine Land: https://searchengineland.com/google-search-update-aims-to-show-more-diverse-results-from-different-domain-names-317934
- [Practice] Practitioner convention used by content strategists and keyword-clustering tools; no
  Google rule behind it.

## Scope and choice

1. **Only map topics the business can speak about from experience.** Drop parent topics where the
   site has no first-hand knowledge to offer; Google's guidance asks whether content shows
   first-hand expertise and a reason to exist beyond search traffic. The agent proposes parents
   from the crawl and the user confirms. [G-helpful]
2. **Prioritise on four things: relevance, business value, demand, traffic potential.** Demand
   and traffic potential come from Search Console; relevance and value come from the user, as a
   0-3 flag (0 = drop, 1 = low, 2 = normal, the default, 3 = high). A topic low on two of the four
   is a candidate to drop; the agent makes that call and says why. [Practice]

## Clustering

3. **Cluster by how searches behave, not by how words look.** Queries that the same pages answer
   belong together. Wording overlap is the weakest evidence and is labelled `wording`,
   `confidence: low`. [Practice]
4. **Shared results decide membership, and every member is compared with the lead only.** With
   top-10 result lists, a query joins when it shares at least 3 of 10 URLs with the lead (4 is
   stricter). With Search Console query+page rows, a query joins when its ranking pages overlap
   the lead's (default: at least 1 shared page holding 50% of impression share in common). A page
   counts as ranking for a query only at average position 20 or better (setting), so a home page
   shown deep in the results for many unrelated searches does not pull them into one cluster;
   such queries fall back to the wording method. Members are never compared with each other, so clusters do not chain. Thresholds are workflow
   settings, not Google rules. [Practice]
5. **One lead query and one primary URL per cluster.** The lead is the highest-impression query;
   the primary URL is the page with most of the cluster's impressions. [Practice]
6. **Group clusters under parent topics with a hub page.** Every kept cluster has a parent; a
   parent without a hub page is itself a gap. Roughly 5-10 parents is a convention, not a limit;
   more than 20 sub-topics under one parent is hard to read. [Practice]

## Intent and page type

7. **Intent belongs to each query, not to a cluster.** Pattern words give a first label
   (informational, commercial, transactional, navigational); no match is `unclear` and goes to the
   agent. A cluster whose top three queries disagree is `mixed`, never forced to one intent.
   [Practice; Google describes query intent in G-starter terms of what the searcher wants]
8. **The page type must fit the lead intent.** A "best"/"vs" lead served by a how-to or a
   definition, or a "how to" lead served by a list, is flagged for the agent to confirm.
   [Practice]

## Gaps and fallback

9. **A gap is demand with no page that fits.** Either no page matches and none ranks, or the only
   ranking page sits beyond position 20 and its title/H1 are about something else (a fitting page
   past 20 is an update). Default threshold: the cluster is in the top third of
   cluster impressions (adjustable). Customer questions with no matching page are reported as
   `gap (manual)` with no impressions claimed. [Practice]
10. **With no data, label everything unproven.** Groups built from pasted People Also Ask,
    autocomplete, customer or sales-call questions carry `evidence: user-supplied, unproven`; the
    agent's own additions are tagged `agent idea`. Never invent volumes or impressions.
    [Practice]
11. **Skip topics with no real reader job.** If nobody would read the page to get something done,
    it does not go in the plan, whatever the numbers say. [G-helpful]
12. **One page per need, not per keyword variant.** Plurals, word order and close synonyms share a
    page; separate near-identical pages made to catch variants look like doorway pages. [G-spam]

## Competing pages (cannibalisation)

13. **Competing pages means two or more of your pages splitting the same searches.** Measured
    only with query+page data: each URL needs at least 10% of the cluster's impressions and at
    least 30 impressions (our noise floor). [Practice]
14. **Confirm it is a real problem before acting.** Overlap matters less when one page already
    holds the top three steadily (position 3.0 or better, and 3.5 or better on 80% of days when
    dated data exists): the scripts mark that `leave_alone`. The agent confirms every case and
    writes a one-line reason. [Practice]
15. **Same page type: merge. Different page types: differentiate.** Merge into the stronger URL
    (most clicks, then impressions, then inlinks), 301-redirect the other, and update internal
    links. Different types each get a distinct lead query. [G-redirects, G-dupes for the
    redirect and consolidation mechanics; the choice itself is Practice]
16. **Three or more competing pages with the same intent is a consolidation candidate.** Google
    has said it generally shows no more than two results from one site for a query (site
    diversity change, June 2019); the "three or more" trigger is our inference. [G-diversity for
    the two-result statement; the trigger is Practice]

## Length

17. **No word-count targets.** Google says it has no preferred word count. Any length shown is the
    average of the user's own ranking pages, labelled "for reference only". [G-helpful]

## Internal links

18. **Every indexable page needs at least one link from another page on the site.** Pages with
    none are orphans; one is weak; navigation-only links are listed separately because they are
    not contextual. Noindex and canonical-elsewhere pages are out of scope. A page Google shows in
    Search Console that a full, unfiltered crawl never reached has no crawled link and is not in
    the sitemap: list it as a likely orphan. [G-links, G-starter]
19. **Hubs and spokes link both ways.** Each spoke links to its hub, the hub links to each spoke,
    and each spoke links to at least one sibling. Body links count; navigation does not.
    [Practice, built on G-links]
20. **Links must be crawlable and anchors descriptive.** Google follows `<a>` elements with an
    `href`; `onclick` spans, `javascript:` links and href-less anchors are not reliable. Anchor
    text should say what the target is about: not "click here", not empty, not an image with no
    alt text, and not stuffed with the exact keyword [G-links, G-spam]. Not the same words
    pointing at different pages [Practice]. Stuffed = more than 70% of body links to a page, from
    at least 5 pages, use the exact lead query (heuristic setting) [Practice]. Menus count as
    navigation whether they sit in `<nav>`/header/footer tags or in elements marked
    `role="navigation"` or with a menu, nav, footer, sidebar or breadcrumb class or id.
21. **Place links in sentences that already talk about the target.** One suggested link per
    paragraph and at most three per page from this run; never from navigation or footer; skip
    pages that already link to the target; when no sentence fits, propose where to add one rather
    than a navigation link. [Practice, built on G-links]

## Planning and measuring

22. **Map existing pages before proposing new ones.** Check every cluster against the crawl and
    Search Console first; updating or merging an existing page beats writing a new one. [Practice]
23. **Rank fixes by opportunity.** Positions 4-20 (close to the top) score highest, pages already
    in the top three score lowest, and effort divides the score (update 1, merge 1.5, new page 2).
    The weights are heuristics and are printed with each row. [Practice]
24. **Measure after weeks, against the same clusters.** Compare a later export with the original
    clusters, per day, after at least four weeks. Report movement, never cause, and flag site-wide or seasonal shifts.
    [GSC-report, GSC-limits for what the numbers mean; timing is Practice]

## Things not to claim

25. **Myths and limits the report must not repeat.**
    a. There is no "topical authority" score; do not report one.
    b. Average position in Search Console is an impression-weighted average, not a rank. [GSC-report]
    c. Anonymised queries are missing, so query totals are lower than property totals. [GSC-limits]
    d. The API returns top rows up to 25,000 per request, not guaranteed all rows. [GSC-api, GSC-limits]
    e. There is no ideal number of internal links per page; no target count is set anywhere.
