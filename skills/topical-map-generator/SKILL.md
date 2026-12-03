---
name: topical-map-generator
description: Builds a topical map from data the user already has. Clusters a whole Search Console export into topics with one lead query each, crawls the site to map every page to a topic, and ranks the fixes - content gaps, orphan pages, competing pages to merge or tell apart, intent mismatches, missing hub-and-spoke links and weak anchor text - with link sentences ready to paste. Works site-wide and in bulk (thousands of queries, up to 500 pages per crawl). With no data it groups pasted questions and labels them unproven. Use when someone asks for a topical map, topic clusters, a pillar and cluster plan, a content gap analysis, a keyword cannibalisation check, orphan pages, an internal linking plan, or "what should I write next" for their site.
license: MIT
---

# Topical map generator

Measures the site first, then proposes. The scripts crawl the site, read a Search Console export,
group queries into clusters by what actually ranks, match each cluster to the page that serves
it, and rank the work: gaps (demand with no page), pages to update, competing pages, orphans,
missing hub/spoke links and weak anchors. You (the agent) make the judgment calls the data cannot:
which parent topics the business can speak to, whether an overlap is a real problem, which link
sentence reads naturally. The output is a plain-language plan with the top 5 fixes first.

## Safety

- Before installing a package, adding an MCP server or connecting any service, list what it is, why this run needs it and what data it will receive, then wait for a yes. Ask again for each new item and each new run.
- Sign-ups: the agent may open the sign-up page and, after a yes, fill in the user's email. The user finishes the confirmation, Google sign-in and any terms checkbox; the agent then stores the key in the local `.env`. Never type, ask for or store a password; never accept terms for the user.
- Send the user's email, site data or files only to the service they just approved. Pages are fetched directly from the site being checked; nothing goes to the pack's authors.
- Keys live in a local, git-ignored `.env` file and are never printed or written to reports.
- If the user says no to a connection, continue in reduced mode.
- Full policy: SAFETY.md at the root of this pack.

## Modes

### Reduced mode (nothing to install or connect; the default)

Any mix of these inputs works; more gives a better map.

| Input | How the user gets it | What it unlocks |
|---|---|---|
| Site URL | typed | polite crawl: robots.txt, sitemap, 500-page cap |
| URL list (one per line) | pasted or a file | only those pages; no orphan check (no full link graph) |
| Saved HTML folder | "Save page as" | parsed offline; no orphan check |
| Search Console CSV | Search Console > Performance > Export | clusters, gaps, competing pages, priority |
| Per-page exports | filter Performance to one page, export Queries, repeat | query+page pairs without any connection |
| Pasted questions | People Also Ask, autocomplete, customer or sales-call questions | no-data fallback, labelled unproven |

Tell the user these limits plainly:

- The Performance report's Queries and Pages tabs export as separate tables, so a normal export
  has no query-to-page pairing. Clusters then fall back to wording (labelled weaker) and competing
  pages cannot be measured. Per-page exports fix this: save each as `page__<path>.csv` (for
  example `page__blog__spf-guide.csv` for /blog/spf-guide/, `page__home.csv` for the home page)
  in one folder and pass `--gsc-dir`. The UI export is commonly reported to stop at 1,000 rows
  per table; ask the user to check the row count of their file rather than stating it as fact.
- Looker Studio's Search Console connector has a URL-impression table with query and page
  together that exports to CSV without code. Mention it as worth trying; its row limits were not
  verified for this skill, so the user should check them.
- If the crawl hits its cap, orphan results are marked unreliable.

### Connected mode: Search Console through an open-source MCP server

Adds query+page pairs, up to 25,000 rows per request with paging, any date range up to 16
months, and dated rows for the "stable top 3" test. Search Console API access has no charge.
Options checked for this skill (all MIT, all read-only by default):

- `mcp-server-gsc` (npm, repo ahonn/mcp-server-gsc): recommended, smallest tool surface. Use its
  `search_analytics` tool with dimensions `page,query`, `rowLimit` 25000 and `startRow` paging.
  Do not add `--write` to `auth login` or set `GSC_ALLOW_WRITE`; this skill only reads.
- `mcp-gsc` (repo AminForou/mcp-gsc, run with `uvx`): pages past 25,000 rows. Its README also
  promotes a hosted paid product; do not recommend that, only the open-source install.
- `@appsyogi/gsc-mcp-server` (npm): fine alternative; keep its default read-only scope.

Setup cost, stated honestly: every one of these needs the user's own Google Cloud project. There
is no route that skips creating a project among the open-source servers. Lowest setup first:

1. Reduced mode CSV or per-page exports: no Google Cloud at all.
2. `mcp-server-gsc` with an OAuth "Desktop app" client: create a project, enable the Search
   Console API, set up the consent screen (add themselves as a test user while it is in
   Testing), create the Desktop client, download its JSON, then run
   `npx mcp-server-gsc auth login --client-secret <file>` and sign in once in the browser.
3. Service account: more steps (the account must be added as a user on the property). Only for
   automation; do not offer it to non-technical users.

Sign-up flow: list what you want to install (the MCP server), why (query+page pairs), and what it
receives (their Search Console data, kept on their machine); wait for a yes. You may open
console.cloud.google.com in their own browser and, after a yes, fill in their email where asked.
They click through project creation, the consent screen, "Allow" and any terms checkbox. Before
writing `.env`, check that the working folder's `.gitignore` lists `.env` and `client_secret*.json`;
if not, offer to add them and wait for a yes. Keep the downloaded JSON outside any repository.
Store only the JSON file's path in the local `.env` as `GSC_CLIENT_SECRET_FILE=...`; never print
the file's contents. Tell the user the server keeps its own login in `~/.config/mcp-server-gsc/`,
outside `.env`, and that `npx mcp-server-gsc auth logout` removes it. A "no" at any step means
reduced mode.

Pulling the data: property `sc-domain:example.com` for a domain property. A domain property
blends www, non-www and any other host, so exclude non-canonical hosts with a page `notContains`
filter and compare totals with and without it. Dimensions `query,page` (add `date` for the 28-day
stability check). Loop `startRow += 25000` until a short page returns. Save each response as the
tool returned it (`gsc_rows.json`; several pages of rows go in one folder, passed with
`--gsc-dir`). The scripts read that JSON directly: `keys` in either dimension order, CTR as `0.04`
or `"4%"`, and pages given as paths (`/blog/post/`) when you pass `--site`. To keep a CSV instead,
first map each row to `query`, `page`, `clicks`, `impressions`, `ctr`, `position` keys, then call
`seokit.gsc.write_rows(rows, "gsc_rows.csv")`; raw API rows passed to `write_rows` lose their query
and page. Default windows: 90 days for gaps, 28 days with dates for the top-3 test.

Result overlap for brand-new topics needs top-10 result lists. This skill does not fetch search
results. If the user already has them from a tool they own, pass them as `--serp-json`
(`{"query": ["url1", ..., "url10"]}`). PageSpeed Insights is not used here.

## Steps

Scripts live in `scripts/` (Python 3.9+, nothing to install). Every script takes `--out` and
`--quiet` and prints one plain line on failure.

1. Ask for: the site URL, whether they have Search Console access, brand terms (for
   `--brand`), and the 5-10 parent topics they can speak to from experience (rule 1). Offer to
   propose parents from the crawl for them to confirm.
2. Show the Safety block's promises in one or two sentences and offer reduced mode first. Run
   the connected-mode sign-up flow above only after a yes.
3. Crawl. Tell the user it fetches pages from their site only, waits between requests and
   respects robots.txt.
   `python3 scripts/crawl_site.py --site https://example.com --out site.json`
   (or `--urls urls.txt`, or `--html-dir saved/ --site https://example.com`).
   The crawl takes pages in sitemap order, so on a site bigger than the cap it can spend the cap
   on pages no query points to. If the note says the cap was reached, crawl the folders the
   Search Console pages live in (`--include '^/(blog|guides)/'`) or raise `--max-pages`.
   A crawl limited with `--include` or `--exclude` never sees links from the other sections, so
   its orphan list is marked unreliable; for the orphan check, run one full crawl as well.
   If the start page redirects to another domain, the script stops and names the address to use.
4. Get Search Console rows: their CSV, a per-page folder, or the MCP pull saved as JSON.
5. Cluster: `python3 scripts/cluster_queries.py --gsc gsc_rows.csv --site https://example.com --brand "acme,acme inc" --out clusters.json`
   (or `--gsc-dir exports/ --site https://example.com`; `--gsc` also takes the saved MCP JSON).
   Read `warnings`. Review every `confidence: low` cluster over 8 members and any cluster that
   looks wrong; note merges or splits as judgement calls. A page counts as ranking for a query only
   at average position 20 or better (`--max-share-position`), so deep home-page impressions do not
   merge unrelated topics. Address variants of one page
   (`#jump-link`, trailing slash, www) count as that page; a note says how many were folded.
6. Draft the hierarchy and map:
   `python3 scripts/map_topics.py --site site.json --clusters clusters.json --suggest-hierarchy hierarchy_draft.json --out map.json`.
   Edit the draft: name parents in plain words, move clusters, set each `hub_url` (null if no
   hub exists), drop parents the business cannot speak to. Save as `hierarchy.json`. Write
   `values.csv` (`lead_query,value`, 0-3) from the user's answers; 0 drops a topic. Topics the
   draft could not place sit under "Not grouped yet": move each or drop it. The draft only makes
   a page a hub when it links to the topics from its own sentences or its headline names them, so
   on a large site expect a long "Not grouped yet" list rather than wrong hubs. Put customer
   questions in `questions.txt` if they gave any. Re-run:
   `python3 scripts/map_topics.py --site site.json --clusters clusters.json --hierarchy hierarchy.json --values values.csv --questions questions.txt --out map.json`
7. Links: `python3 scripts/audit_links.py --site site.json --map map.json --hierarchy hierarchy.json --out links.json`
8. Judgement pass (rules 2, 6, 7, 8, 11, 12, 14, 15, 21): apply rule 2 (drop topics low on two
   of relevance, value, demand, traffic potential, and say why), rule 6 (report each
   `hierarchy_checks.hub_missing` parent as a gap: write the hub page), and rule 12 (merge
   near-identical variant topics instead of planning separate pages). For each row with `needs_confirmation`, decide
   merge, differentiate or leave alone and write a one-line reason; settle `unclear` and `mixed`
   intents from the lead query and the page; confirm `intent_mismatch` flags; drop topics with no
   reader job; pick the link sentences that read naturally and write a descriptive anchor for
   each (fill `suggested_anchor`); for `no_natural_spot`, say where a sentence could go.
   Rows flagged `page_not_crawled`, hub entries with `spokes_not_crawled` and questions flagged
   `maybe_missed_by_crawl` were judged without seeing the page; say so next to those fixes.
   Report each `orphans.search_console_only` page as a likely orphan: Google shows it, but no
   crawled page links to it and it is not in the sitemap. If `orphans.reliable` is false, give
   its `reason` next to the orphan table.
9. Write the report below. Save the JSON files beside it. Offer a re-check in 4+ weeks:
   `python3 scripts/compare_exports.py --before old.csv --after new.csv --clusters clusters.json --map map.json`
10. No Search Console data at all: collect ideas into `ideas.txt` and run
    `python3 scripts/seed_topics.py --seed "email deliverability" --ideas ideas.txt --site site.json`.
    Open the report with its `banner`. Tag your own additions `agent idea`.

Never invent queries, impressions, positions or volumes. Anything not from a script or the user
is marked "idea, unproven".

## Rules

Apply [references/rules.md](references/rules.md) when judging. Each row in `map.json` carries
`rule_refs`. Rules marked Practice are conventions; say so when a fix depends on one.

## Report format

Lead with the five highest-scoring fixes (`tier: fix_first`, then `next`), each as: what to do,
the evidence number, why it matters, in that order. Define each term in one clause the first
time: gap, competing pages (cannibalisation), orphan, hub, spoke (a page that covers one
sub-topic and links back to the hub), 301, anchor text, position (the average spot your page
holds in Google's results; 1 is the top), title (the headline shown in Google's results), H1 (the
page's main on-page headline). Statuses in plain
words: `gap` = people search for it and no page of yours fits (none ranks, or the one that ranks
past 20 is about something else); `update` = a page of yours fits but can do better (position 4 or
lower, or top 3 without the topic in its title or H1), so improve that page instead of writing a
second one; `merge` = two of your pages split the same
searches; `existing` = fine as is; `new` = a smaller topic with no page yet. Then a one-paragraph
summary, the full tables (gaps, competing pages, orphans and weak pages, hub and spoke links,
anchor text to fix, link sentences), "What I did not check", and "Judgement calls I made" so the
user can overrule them. Never report a "topical authority" score or a target word count; footnote
whether each fix rests on Google documentation or a convention.

Example input: `gsc_rows.csv` (3,240 queries, 90 days, query+page) and a crawl of example.com.

Example output:

```
# Topical map check for example.com (500 pages crawled (cap reached), 3,240 Search Console queries, 90 days)

## Do these first
1. Write a page on "email warm-up schedule" (a gap: people search for it, but no page of yours
   fits). It showed in Google 1,820 times; the only page of yours Google tried is the pricing
   page, at position 31 (its average spot in Google's results; 1 is the top). Best fit: a how-to under your Email deliverability hub (the main page
   for the topic).
2. Merge /spf-record-setup/ into /spf-guide/ (competing pages: two of your pages split the same
   searches, so neither ranks well). Both are how-to guides for "spf record". Keep /spf-guide/
   (more clicks), add a 301 (a permanent redirect) from the other, then update the 6 links to it.
3. Link the hub to /dmarc-explained/. Sentence already on the hub: "Once SPF and DKIM pass, add
   a dmarc record so receiving servers know what to do with mail that fails." Anchor: "dmarc record".
4. /old-checklist/ has no links pointing to it (an orphan). No sentence fits yet; add one to
   /email-deliverability/ under "Before you send".
5. Put "email marketing software" in the title (the headline shown in Google's results) and H1
   (the page's main on-page headline) of /best-email-tools/: it sits at position 11 (its average
   spot in Google's results) with 2,400 impressions, close to page one.

## Summary
7 parent topics, 41 clusters. Gaps: 9. Orphans: 6. Competing pairs: 4 (3 to merge, 1 to tell
apart). Missing links between hubs and their spokes (pages on one sub-topic): 17. Weak anchors: 23 ("read more" x14).

## What I did not check
Positions are Search Console averages. Anonymised queries are missing, so totals run low. The
crawl reached its 500-page cap, so some orphans may be false alarms.

## Judgement calls I made
- Left /bounce-rate/ and the hub both ranking for "bounce rate": /bounce-rate/ holds position 2.
```
