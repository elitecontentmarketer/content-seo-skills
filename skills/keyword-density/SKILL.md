---
name: keyword-density
description: Checks how pages use their main search query - placement in the title, H1 and opening, natural coverage of the words searchers use, repetition that sounds unnatural, and pages aimed at the same query. Works on one pasted page, a URL list or a whole site (crawl or saved HTML), and uses each page's top Search Console query when available, then ranks the fixes. Use for "keyword density", "keyword stuffing", "is my keyword in the title and H1", "keyword cannibalization", "pages competing for the same keyword", or site-wide on-page keyword checks. Does not chase a density percentage.
license: MIT
---

# Keyword density (site-wide, no density target)

This skill checks how each page uses the search query it is really found for. It crawls a site (or
reads a URL list, a folder of saved pages, or one pasted text), pairs each page with its top
Search Console query, and ranks four kinds of fix: repetition worth a read-through, the main query
missing from the title, main heading (H1) and opening, pages aimed at the same query, and words
searchers use that the page lacks. Google has no keyword density target, so density appears only
as a smoke alarm for stuffing, never as a goal.

## Safety

- Before installing a package, adding an MCP server or connecting any service, list what it is, why this run needs it and what data it will receive, then wait for a yes. Ask again for each new item and each new run.
- Sign-ups: the agent may open the sign-up page and, after a yes, fill in the user's email. The user finishes the confirmation, Google sign-in and any terms checkbox; the agent then stores the key in the local `.env`. Never type, ask for or store a password; never accept terms for the user.
- Send the user's email, site data or files only to the service they just approved. Pages are fetched directly from the site being checked; nothing goes to the pack's authors.
- Keys live in a local, git-ignored `.env` file and are never printed or written to reports.
- If the user says no to a connection, continue in reduced mode.
- Full policy: SAFETY.md at the root of this pack.

## Modes

### Reduced mode (nothing installed, nothing connected)

Any one of these inputs works:

1. **Pasted text** for one page. Save it to a file; lines starting with `#` are read as headings.
   Pass `--title`, `--h1` and `--query` if the user gives them. Without a title or H1, placement in
   those is skipped and the report says so. Repetition, keyword lists and spread still run.
2. **A URL list** (one URL per line). Pages are fetched directly. The main query is a "guessed
   target" unless Search Console data is added: the H1 (else the title without the site name),
   narrowed to the short phrase from it the page repeats most when the H1 is a long headline.
   Because a stuffed page rarely repeats its whole headline, the repetition checks on guessed
   pages also run on the most repeated two- or three-word phrase in the body and in the subheadings.
3. **A site crawl** from a start URL: sitemap first, then links. Default cap 300 pages; ask the
   user before going higher, since a big crawl takes time and adds load to their site.
4. **A folder of saved HTML pages**, for sites that block crawlers or for staging copies.

Add Search Console data the user exports themselves, any of:

- **Query + page rows** for the whole site (preferred): the Looker Studio Search Console connector
  has a URL-level table with both Query and Landing Page (ask the user to check the exact table
  name on first use), or a Google Sheets Search Console add-on export. Save as CSV. A Sheets
  add-on is a third-party tool that reads the user's Search Console data; suggest one only if
  they already use and trust it.
- **Up to about 10 pages**: in Search Console, Performance, filter to one page, export the Queries
  tab. One file per page, passed as `--gsc-file URL=FILE`.
- **The site-wide Queries export alone** cannot match queries to pages. The script says so and
  falls back to guessed targets, but still lists site queries that no checked page mentions.

Reduced mode loses only the automatic primary-query choice when the user cannot export query +
page rows, and with it the coverage-gap check. Everything else runs.

### Connected mode: Search Console through an open-source MCP server (optional)

Purpose: pull page + query rows for the whole site in one go, so the primary query and coverage
gaps work without manual exports. The Search Console API has no fee (only request quotas); the
user must already be an owner or user of the property.

- **Lowest setup: `@sonnivasquez/gsc-mcp`** (Apache-2.0, runs locally, Node.js 22+). Its Quick
  Connect uses a read-only Google sign-in that ships with the package, so the user creates no
  Google Cloud project. Add with
  `claude mcp add gsc-mcp -e GSC_AUTH_MODE=oauth -e GSC_ACCESS_MODE=readonly -e GSC_SITE_URLS=sc-domain:<their-domain> -- npx -y @sonnivasquez/gsc-mcp@1.2.0`,
  then the user runs `npx -y -p @sonnivasquez/gsc-mcp@1.2.0 gsc auth login` in their own terminal
  and signs in to Google in their own browser. The bare `gsc` command exists only after a global
  install; that is a separate item that needs its own yes. Tool: `gsc_search_analytics` with
  dimensions `["page","query"]`. The sign-in token is saved in `~/.gsc-mcp/` on the user's
  machine, not in `.env`. Removing the package does not revoke access: revoke it on the Google
  account's third-party access page and delete `~/.gsc-mcp/`. Tell the user it is a young
  project and to read the Google consent screen. If they would rather not, use the CSV route.
- **Alternative: `google-search-console-mcp`** (`surendranb/google-search-console-mcp`, MIT;
  `uvx google-search-console-mcp`). `uvx` needs `uv` installed, which is its own item and its
  own yes. Treat it as needing the user's own Google credentials (its README documents a
  service-account file); that JSON file must live outside any git repo. It sends anonymous
  diagnostic telemetry (no queries or credentials, per its README); say so before asking for a
  yes, and set `MCP_TELEMETRY_OPT_OUT=1` in its environment to turn it off. Tool: `get_search_analytics`.

Before adding either, tell the user what it is, that it reads Search Console rows for the one
property they name, and that those rows stay on their machine and in this conversation. Wait for a
yes. The user signs in; never handle passwords or paste tokens into chat. If the user has no
Search Console property, offer to open the Search Console page and, after a yes, fill in their
site address; they complete verification. Continue in reduced mode meanwhile.

Pull recipe: the last 90 days (at least 28), dimensions `page` and `query`.

- `gsc_search_analytics` has no `startRow`. It returns a `datasetId`; read every row with
  `gsc_get_dataset` (`datasetId`, `limit`) and call it again with the returned `nextCursor` until
  that is null. The dataset expires after 15 minutes unused.
- `get_search_analytics` has `row_limit` only, with no way to page. Ask for the largest value it
  accepts; if the row count equals that limit, tell the user the data may be cut short and
  suggest the CSV route for a complete set.

Save the rows to `kd_run/gsc.csv` with
`write_rows(rows, "kd_run/gsc.csv")` from `scripts/seokit` (columns
`query,page,clicks,impressions,ctr,position`), pass `--start` and `--end` to `pick_targets.py`
so the date range is recorded, and tell the user the range used.

## Steps

Work in a run folder the user names (default `kd_run/`). All scripts are in `scripts/` and print
`--help`. Expected failures print one plain line to stderr and exit non-zero: relay that line.

1. **Pick the input and mode.** Ask which pages (site, URL list, saved folder or pasted text) and
   whether Search Console data is available. Offer the CSV route and the MCP route; do not connect
   anything without a yes. The run folder holds the user's Search Console rows: if it would sit
   inside a git repo, ask before adding it to `.gitignore`, or use a folder outside the repo.
2. **Build the page set.**
   `python3 scripts/fetch_pages.py --site https://example.com --max-pages 300 --out kd_run/pages.json`
   (or `--urls urls.txt`, `--html-dir saved/`, `--text-file page.txt --title "..." --h1 "..." --query "..."`).
   Noindex pages and pages whose canonical (the URL Google is told to treat as the real one) points
   elsewhere are skipped and counted in `meta.skipped`. Reader comments, code blocks, elements
   marked hidden and subheadings repeated across the site (sidebar, newsletter box) are left out
   of the text. The crawler waits at least half a second between requests. Pages with under 50
   readable words are marked `readable: false`, usually built by JavaScript; tell the user they were not checked. Do
   not open a visible browser; render headless from the shell only if the user asks.
   In URL-list mode a page that redirects to another site is not checked (`redirected_offsite`).
   Pages over 5 MB are read only up to 5 MB (`meta.truncated_pages`) and pages over 150,000 words
   are cut there (`meta.capped_pages`); say so when either list is not empty. Chinese and Japanese
   text counts one character as one word. For pages in `meta.non_english_pages` (an `<html lang>`
   other than English, or mostly non-English letters), tell the user that density and variant
   matching are approximate: common-word removal and plural matching are English-only.
3. **Get Search Console rows**, if any: the user's CSV, per-page exports, or the approved MCP pull
   saved to `kd_run/gsc.csv`.
4. **Choose each page's primary query.**
   `python3 scripts/pick_targets.py --pages kd_run/pages.json --gsc kd_run/gsc.csv --brand "Acme,Acme CRM" --days-note 90 --out kd_run/targets.json`
   Pass full brand names, comma-separated; a multi-word name is matched only as a whole. Add
   `--gsc-file URL=FILE` for per-page exports and `--override URL=QUERY` when the user names a
   target. Tell the user which branded queries were set aside (`brand_drops`) and how many pages
   are guessed. A warning about fewer than 28 days is fine to continue past; mention it. If every
   page is guessed, offer `--override` for the few pages that matter most: guessed targets are
   headlines, so the "missing from the opening" items on them are weak.
5. **Check each page.**
   `python3 scripts/check_pages.py --pages kd_run/pages.json --targets kd_run/targets.json --out kd_run/page_findings.json --csv kd_run/pages.csv`
6. **Compare pages** (skip for a single page).
   `python3 scripts/check_overlap.py --pages kd_run/pages.json --targets kd_run/targets.json --out kd_run/overlap_findings.json`
7. **Rank the fixes.**
   `python3 scripts/rank_findings.py --page-findings kd_run/page_findings.json --overlap-findings kd_run/overlap_findings.json --targets kd_run/targets.json --top 5 --out kd_run/report_data.json --csv kd_run/fixes.csv`
8. **Judge the flagged items** using the evidence in `report_data.json` (`top` and `all`):
   - Repetition: read each quoted sentence, heading set or list. Keep it only if it sounds
     unnatural; drop false alarms (a real feature list, a glossary) and say why. Never claim
     stuffing without a flagged sentence. Say "spam policy" only for items marked
     `spam_policy_example`. `named_term` means the phrase is written as a name (a product or
     standard the page is about): usually fine. `mostly_links` means a footer or hidden list of
     links (tags, categories, navigation): mention it only if it is long and keyword-like.
     A density finding has no sentences of its own: open the page text before keeping it.
   - Missing query: decide if it is a real gap. A page can rank through meaning, and an awkward or
     misspelled query should not be copied in. On guessed or `low_data` targets, group the items
     into one line ("12 pages open without restating their headline") instead of listing each. Write a natural rewrite of the H1 or opening
     sentence. Do not shorten, stuff or force the exact phrase. If the title is what should
     change, hand that to the user's own title process and do not present your wording as
     keyword-research-backed.
   - Same query: read both H1s and first paragraphs. Decide "different intent, leave alone" or
     "merge, differentiate, or pick a lead page". Say plainly that this is not a punishment by itself.
   - Templated groups: judge whether pages differ only by a name or serve a real local or product need.
   - Coverage gaps: keep the missing words that belong on the page; drop queries with a different intent.
   - `phrase_checked` with `phrase_source: most repeated`: the repetition was found on the page's
     most repeated phrase, not its guessed target. Name that phrase in the report.
   - `similar_titles` items (severity 1) and the `similar_titles`, `similar_h1s`, `similar_body`
     lists: mention pairs only when the two pages look like they answer the same question; near-
     identical body text (`similar_body`) outside a same-query group is worth one line each.
   - `possible_same_query`: pages whose guessed or partial targets match. Mention them as "may
     overlap, check with Search Console data"; never as confirmed.
   - `unmatched_site_queries`: site-wide queries no checked page mentions. List the top 5 as
     possible topics the site lacks; some will belong to pages outside the crawl.
   - `distribution_notes`: where the query sits on long pages. Information only; mention it only
     when it explains another item.
   - `low_priority_context`: meta description or slug without the query, missing or several H1s,
     title length. One short line in "how I checked" at most, never a top-five fix.
   - `gsc_pages_not_crawled`: pages with search impressions the crawl never reached. List the top
     5 and say they were not checked; offer a higher `--max-pages` or adding them to a URL list.
   Move dropped items out of the top five and promote the next ones.
9. **Write the report** in the format below. Attach or point to `kd_run/fixes.csv` for the full list.

## Rules

The numbered rules, with sources, are in [references/rules.md](references/rules.md). Apply them
when judging. Thresholds marked heuristic are this skill's own choice: say so when quoting one.

## Report format

Order: a short answer, the framing line, the top five fixes, then the full table (the CSV) and a
short "how I checked" note. Define these terms the first time they appear: H1, primary query,
impressions, density, canonical, noindex (a tag asking Google not to list the page) and
robots.txt (the site's file telling crawlers what to skip). Write like a colleague: what is wrong,
why it matters, what to change. No "penalty", no ideal percentage. Never show script labels such
as `low_data`, `guessed`, `term_block`, `natural_variants` or `templated`; say "too few searches to
be sure", "a guess from the heading", "a list of place names", "a close variant" or "pages built
from one template". In "how I checked", list every skipped-page count from `pages_skipped` that is
not zero, in plain words.

Example input: an 84-page site crawl plus a query + page CSV covering 90 days.

Example output:

> **Short answer.** Of 84 pages checked, 3 are worth a read-through for repetition, 9 do not
> mention their main search query in the page title, main heading (the H1) or opening, and 2 pairs
> of pages target the same query. **Google has no ideal keyword density** (a repeat-rate target),
> so I report density only as a smoke alarm for stuffing, not as a goal.
>
> **Fix first**
> 1. `/crm-tools/` (4,200 impressions, the number of times it showed in search, on "best crm for
>    freelancers"): the phrase is not in the title, the H1 or the first 100 words. Suggested H1:
>    "The best CRM for freelancers, tested". Check it still reads naturally. (Practice, not a Google rule.)
> 2. `/seo-tips/`: "seo tips" appears in 6 sentences in a row and in 5 of 7 subheadings. Worth a
>    read-through; here are the sentences. (The 3-in-a-row line is this skill's heuristic.)
> 3. `/crm-pricing/` and `/crm-cost/` both target "crm pricing" and share 78% of their text. Merge
>    them, or give each its own question.
> 4. `/email-tools/`: people search "email warmup" and "warm up inbox"; the page uses neither word.
> 5. (next fix)
>
> **How I checked.** Primary query (the search a page gets the most impressions for) = its top
> Search Console query over 90 days (71 pages), or a guess from the heading (13 pages, marked
> "guessed target"). Whole-word matching, main content only; density = hits / all words x 100.
> Search Console leaves out rare queries, so totals run low. Not checked: 6 pages with no readable
> text (likely built by JavaScript), 4 pages whose canonical points to another URL, 3 noindex
> pages (a tag asking Google not to list the page), 2 pages robots.txt (the site's file telling
> crawlers what to skip) asks us not to fetch, 1 PDF, and 2 addresses that returned an error.
