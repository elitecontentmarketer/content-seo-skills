---
name: geo-checker
description: Crawls a whole site, URL list or Search Console export and checks every page for what stops AI search tools (Google AI Overviews and AI Mode, ChatGPT search, Perplexity, Claude) from fetching, reading and quoting it - AI bot access in robots.txt, firewall blocks, noindex and nosnippet, text missing from the raw HTML, dates that disagree, missing authors, unsourced statistics, broken structured data - then groups the same fix across pages and ranks what to fix first, weighted by Search Console impressions when available. Use when someone asks "is my site ready for AI search", "GEO audit", "can ChatGPT or Perplexity see my site", "am I blocking AI bots", "why am I not in AI Overviews", "AI search readiness check", or wants a site-wide or bulk generative engine optimization check. Works with nothing connected from a site address, URL list, exported CSV, saved HTML or pasted text; an open-source Search Console MCP server adds Google's own indexing view.
license: MIT
---

# GEO checker

Checks a whole site for the known blockers between its pages and AI search answers: bots shut out
by robots.txt or a firewall, pages that cannot be indexed or quoted, articles whose text only
appears after JavaScript runs, and the content and trust gaps the evidence supports (unsourced
figures, missing bylines, dates that disagree, structured data that does not match the page). It
groups the same fix across many pages and ranks by "fix first". The output is a checklist tally,
never a prediction: pages are "ready" or "not ready", and nothing in the report promises that a page
gets quoted.

## Safety

- Before installing a package, adding an MCP server or connecting any service, list what it is, why this run needs it and what data it will receive, then wait for a yes. Ask again for each new item and each new run.
- Sign-ups: the agent may open the sign-up page and, after a yes, fill in the user's email. The user finishes the confirmation, Google sign-in and any terms checkbox; the agent then stores the key in the local `.env`. Never type, ask for or store a password; never accept terms for the user.
- Send the user's email, site data or files only to the service they just approved. Pages are fetched directly from the site being checked; nothing goes to the pack's authors.
- Keys live in a local, git-ignored `.env` file and are never printed or written to reports.
- If the user says no to a connection, continue in reduced mode.
- Full policy: SAFETY.md at the root of this pack.

## Modes

**Reduced (nothing connected; fully works).** Offer the inputs in this order:

1. A site address. Pages come from the sitemap, or by following links when there is none, up to
   500 pages unless the user raises the cap.
2. A URL list (txt, or CSV with a `url` column).
3. A Search Console CSV the user exported (Performance > Search results > Pages tab > Export; the
   web export stops at 1,000 rows). Pages are fetched, and impressions decide the fix order.
4. Saved HTML files (`--html-dir`) or pasted text (`--text`). Text only runs the content-shape
   checks (rules 11, 13, 14, 16); the report says access, rendering and date checks were skipped.

Reduced mode covers every rule except rule 23 (Core Web Vitals) and Google's own index view (URL
Inspection). All fetching goes straight to the site being checked.

**Connected A: Search Console through an open-source MCP server (optional).** Adds which pages
Google already shows (the seed list and the weighting) and URL Inspection on the top pages (default
50): the canonical Google chose, indexing state, robots state, last crawl. This catches "crawled,
not indexed" and a canonical Google picked differently.

- Servers (both MIT): `AminForou/mcp-gsc` (run with `uvx`; `batch_url_inspection` does 10 URLs per
  call) or `ahonn/mcp-server-gsc` (run with `npx`; its README says up to 100 URLs per batch).
  Suggest whichever runtime the user already has.
- Keep it read-only. This skill only reads, so never set `GSC_ALLOW_DESTRUCTIVE` (mcp-gsc can
  delete sitemaps and change properties when it is true) and use the `webmasters.readonly` scope.
  Pin a version instead of running the newest release on every start (`uvx mcp-gsc@<version>` or
  `npx mcp-server-gsc@<version>`, using the version current when you set it up), and name that
  version in the yes/no question.
- Setup only the user can do: create their own Google Cloud project, enable the Search Console API,
  create an OAuth client of type "Desktop app", accept the consent screen. The agent may open
  `console.cloud.google.com/apis/credentials` and, after a yes, fill in the user's email where a
  form asks. The user signs in, consents and downloads the client file. Suggest keeping that file
  outside the project folder. Before writing `.env`, check that `.gitignore` in the current folder
  lists `.env` (and `client_secret*.json` if the client file is saved here); if it does not, ask to
  add those lines. Then the agent stores only the file's path in `.env` and asks before adding the
  MCP server.
- Limits: URL Inspection allows 2,000 inspections a day and 600 a minute per site (Google's usage
  limits page, checked 2026-12-03). The API does not split out AI Overviews or AI Mode traffic;
  say so and point to Search Console's generative AI report in the web interface.
- Also tell the user to confirm the site is included in "Search generative AI features" in Search
  Console settings; Google requires it and no script can see it.
- The agent saves MCP rows with `seokit.gsc.write_rows` (pages) and writes inspection rows to a CSV
  with columns `url,verdict,google_canonical,coverage_state,robots_state,last_crawl`. Scripts never
  see Google credentials.

**Connected B: PageSpeed Insights (optional, rule 23).** Plan on a key. Calls without one
share a single daily quota with everyone else calling without a key, and in testing (December 2026)
that quota was used up on every try. A key costs nothing and allows 25,000 calls a day. The user
makes it under their own Google sign-in (same sign-up flow as above): open
https://developers.google.com/speed/docs/insights/v5/get-started, choose "Get a Key", pick or
create a project, then copy the key into `.env` as `PAGESPEED_API_KEY`. Before
writing `.env`, check that `.gitignore` in the current folder lists `.env`; if it does not, ask to
add the line. `--env-file .env` makes the script read only that one line, never print it and never
write it to the output. Top 10 pages, mobile, field data only. Never claim it changes citations.

**Local headless render (optional, rule 8).** `--render-with <path to Chrome or Chromium>` runs the
user's own browser headless (`--headless --dump-dom`, never a visible window) on up to 20 pages that
look like empty app shells or have very little raw text. Each run uses a new, empty profile that is
deleted afterwards, so the user's cookies and sign-ins never reach the site, and background calls to
Google services (sync, updates) are switched off. Ask first: it runs a local program against the
user's pages. If there is no Chrome, the raw-text result stands and the report says so.

## Steps

Scripts live in `scripts/` and each has `--help`. Keep one folder per run (here `run/`). The
scripts create missing output folders themselves; `mkdir -p run` up front does no harm.

1. **Scope.** Ask for the site address or file, and confirm the user owns the site or may check
   it. Ask whether they have a Search Console export; if not, carry on without one.
2. **Site-level checks.** `mkdir -p run`, then
   `python3 scripts/geo_site.py --site https://example.com --out run/site.json`
   Add `--probe-bots --confirm-owner` only after the user confirms ownership: it requests 3 pages
   as each AI search bot, one per second, to spot firewall or CDN blocks robots.txt does not show.
   Use `--sample-urls` to pick the pages (for example their top pages from Search Console).
3. **Page scan.** One of:
   `python3 scripts/geo_scan.py --site https://example.com --out run/pages.json --csv run/pages.csv`
   `python3 scripts/geo_scan.py --gsc run/gsc_pages.csv --out run/pages.json --csv run/pages.csv`
   `python3 scripts/geo_scan.py --urls urls.txt ...`, `--html-dir saved/`, or `--text draft.md`.
   Use `--include '^/blog/'` or `--exclude` to narrow it, `--max-pages` to change the cap. Rows in a
   list or export that are not web addresses are skipped and counted in `notes`. If robots.txt
   refuses this pack's own checker (`content-seo-skills`), those pages are marked
   `not_scanned_robots`; whether the AI search bots may fetch them is still tested (rule 3). If rule 8
   flags shells or very short raw text and the user agrees, re-run with `--render-with "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"`
   (or their Chromium path).
4. **Connected extras (only after a yes).** Save Search Console page rows to `run/gsc_pages.csv`
   and URL Inspection rows to `run/inspect.csv`. For Core Web Vitals, pass the Search Console CSV
   (or any URL list, best pages first):
   `python3 scripts/geo_psi.py --urls run/gsc_pages.csv --top 10 --out run/psi.json`
   Without a key this usually stops at once on Google's shared quota; then skip rule 23 and say so.
   With a key in `.env`, add `--env-file .env`:
   `python3 scripts/geo_psi.py --env-file .env --urls run/gsc_pages.csv --top 10 --out run/psi.json`.
5. **Rank.**
   `python3 scripts/geo_rank.py --pages run/pages.json --site run/site.json [--gsc run/gsc_pages.csv] [--inspect run/inspect.csv] [--psi run/psi.json] --out run/ranked.json --csv run/ranked.csv`
   Read `bottom_line`, `top_fixes`, `informational`, `notes` and `limits` from `ranked.json`.
6. **Judgment pass.** `judgment_sample` holds up to 20 pages (top 10 by priority, plus others that
   cover different page types). For each, read its pack and judge:
   - rule 12: do the first 150 words answer or define what the title promises? (judgment, best practice)
   - rule 13: is a flagged section really unclear on its own, or does "It" have a good reason?
   - rule 15: where a heading says best, steps, vs or pricing, would a list or table help? (informational)
   - rule 19: do review, test or comparison pages say what was tested, how and when?
   - rule 20: is AI or automation disclosed where a reader would ask? (informational)
   - rule 11: is each flagged number really a claim that needs a source?
   - rule 16: where `thin_check` is set, is the page thin for what it is for? A short contact page
     or definition can be complete. There is no word-count target; never suggest adding words.
   - confirm the page type; for rule 18 decide whether the topic moves fast enough that the age matters;
     for rule 6 decide whether a probe result is a real block or a cookie banner.
   Say it was a sample and ask before reading more pages.
7. **Write the report** in the shape below. Save it as Markdown next to `ranked.csv` (the user's
   own folder, for example `reports/geo_<site>_<date>.md`). Write fixes in plain words; never
   invent authors, dates or sources, and never suggest changing a date without a real update.
8. If the user asks about FAQ schema, answer lengths, llms.txt or refresh schedules, answer from
   the Folklore section of [rules](references/rules.md): no primary source supports them.

## Rules

The 25 rules, their tiers and sources are in [references/rules.md](references/rules.md). Apply
them when judging. Tier A (access) and B (rendering) fails make a page **Blocked**; C (content
shape) and D (trust) fails, or 3+ warnings, make it **Needs work**; tier E is informational.
**Not scanned** means robots.txt refused this pack's checker but every AI search bot may fetch the
page; say so and do not count it as blocked. Non-HTML files (PDFs) are left out of every count.
Things in `data/folklore.json` are never recommended and their absence is never a finding.
Training bots (GPTBot, ClaudeBot, Google-Extended) are reported as information only: blocking them
is the owner's choice and does not remove a site from AI search answers.

## Report format

Short answer first, then the top 5 fixes, then the table. Define any SEO term in one clause the
first time it appears. The `evidence` strings in the JSON are written for checking, not for
reading: translate them with the glossary below and never paste them into the report verbatim
(write "Google is told not to list this page", not "X-Robots-Tag header says noindex").

Glossary, one clause each:

- **robots.txt**: the file at the root of the site that tells crawlers which pages they may fetch.
- **noindex**: a tag or header asking search engines not to list the page at all.
- **nosnippet / max-snippet**: tags that stop or limit how much of the page's text a search engine
  may quote, including in AI answers.
- **X-Robots-Tag**: the same instructions as the robots meta tag, sent by the server with the page.
- **canonical**: the one address the page tells search engines to treat as the real copy.
- **raw HTML vs after JavaScript**: the page as first sent, before scripts run; many AI crawlers
  read only the raw page.
- **app shell**: a near-empty page that fills in its text with JavaScript.
- **sitemap**: the file listing the site's pages for crawlers.
- **structured data**: hidden labels in the page code that describe it (article, author, dates).
- **H1 / heading levels**: the main title and the sub-headings under it, in order.
- **HTTP status**: the server's answer code; 200 means the page loaded, 404 means not found,
  3xx means a redirect to another address.
- **field data / Core Web Vitals**: loading speed and stability measured on real visitors' devices.

Sections, in order:

1. **Bottom line**: 2-3 sentences. How many pages are blocked or need work (and how many were not
   scanned, with why), what to fix first, and that this is a checklist of known blockers, not a
   prediction.
2. **Top 5 fixes**: for each, what is wrong (with the count and the URL pattern), why it matters
   (one line, citing the source when there is one), what to change.
3. **Full table**: page, status, failing rules, evidence. Point to the CSV for the full list.
4. **Checked and passed**: one line.
5. **Informational**: training bots, `llms.txt`, missing structured data, image alt text, Core Web
   Vitals (they pass only when every measured metric is good; "site-wide data only" means Google
   had too little data for that page), entity consistency, a robots.txt allow-list.
6. **Not checked on purpose**: the folklore items, one line each, "no primary source".
7. **Limits**: no prediction of citations; bots that verify by IP address; the December 2024 date
   on the JavaScript-rendering study; what was sampled or capped (`skipped_cap`).

Use "ready" and "not ready". The only percentage allowed is the pass count, labelled "checklist
tally" ("412 of 530 applicable checks pass, checklist tally").

### Example

Input: `geo_scan.py --site https://example.com` (212 pages) plus a Search Console pages export.

> **Bottom line:** 38 of 212 pages are blocked from at least one AI search tool or have almost no
> text in the raw page. Fix those first. This is a checklist of known blockers, not a prediction
> that pages will appear in AI answers.
>
> **1. PerplexityBot is blocked site-wide (all 212 pages).** Your robots.txt (the file that tells
> crawlers what they may fetch) has `User-agent: PerplexityBot` followed by `Disallow: /`.
> Perplexity says it needs this bot to show you in answers. Remove those two lines if you want to
> appear there.
>
> **2. 31 pages under `/guides/` have almost no text before JavaScript runs (rule 8).** The
> crawlers measured in the last published study (December 2024) do not run JavaScript. These pages
> show under 40 words in the raw page. Ask your developer to render the article text on the server.
>
> **3. 87 posts under `/blog/` have no visible author (rule 17).** Google asks that it be clear to
> readers who wrote a piece. Add a byline linked to an author page.
>
> **4. 9 pages show an updated date that does not match the date in their markup (rule 18).** Make
> the visible and structured dates the same. Do not change a date unless the content really changed.
>
> **5. 14 pages cite statistics with no named source (rule 11).** The one peer-reviewed study
> (Princeton GEO) found sourced statistics and quotations helped visibility in the engines it
> tested. Add the source and a link beside each figure.
>
> **Not checked on purpose:** FAQ schema, answer length targets, `llms.txt` as a ranking factor.
> No primary source supports them.
