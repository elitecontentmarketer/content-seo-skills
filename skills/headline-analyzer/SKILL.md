---
name: headline-analyzer
description: Checks every page title and H1 on a whole site, a URL list or a Search Console export against evidence-backed headline rules, groups duplicate titles, and finds pages whose top search queries are missing from the title or H1, ranked by impressions so the biggest fixes come first. Use when someone asks to audit page titles, check H1s in bulk, find title tag problems, fix duplicate or too-long titles, see which queries a page's headline ignores, rewrite titles site-wide, or asks "why does Google rewrite my titles". Works from a site URL, a URL list, pasted titles or an exported Search Console CSV; connects to Search Console only with the user's approval.
license: MIT
---

# Headline analyzer: bulk title and H1 audit

This skill checks the title tag (the clickable blue line in Google) and the H1 (the big heading at
the top of the page) of every page on a site, against the numbered rules in
[references/rules.md](references/rules.md). When Search Console data is available it adds what the
web tool cannot: for each page, the search queries people actually used, whether the title and H1
contain them, and an order of work ranked by impressions (times the page appeared in search). The
output is a short list of the five fixes that matter most, then a full table, written for a content
marketer rather than a developer. It never edits the site; proposed rewrites are a table the user
applies.

## Safety

- Before installing a package, adding an MCP server or connecting any service, list what it is, why this run needs it and what data it will receive, then wait for a yes. Ask again for each new item and each new run.
- Sign-ups: the agent may open the sign-up page and, after a yes, fill in the user's email. The user finishes the confirmation, Google sign-in and any terms checkbox; the agent then stores the key in the local `.env`. Never type, ask for or store a password; never accept terms for the user.
- Send the user's email, site data or files only to the service they just approved. Pages are fetched directly from the site being checked; nothing goes to the pack's authors.
- Keys live in a local, git-ignored `.env` file and are never printed or written to reports.
- If the user says no to a connection, continue in reduced mode.
- Full policy: SAFETY.md at the root of this pack.

## Modes

### Reduced mode (nothing installed, nothing connected)

Use whatever the user has. Each input unlocks more rules.

| The user gives | Run | Rules it unlocks |
|---|---|---|
| Pasted titles (`.txt`, one per line) or a CSV with `title` (and optional `url`, `h1`) | `score_headlines.py --headlines pasted.csv` | 1-11 (H1 parts need the `h1` column), 17-20 with keywords, duplicates across the set |
| A site URL or a URL list | `collect_headlines.py`, then `score_headlines.py` | adds H1 count, title vs H1, item counts vs the page, language match, page-type guess (4, 5, 11, 12, 13, 21) |
| A target keyword per page (`url,keyword` CSV) | `--keywords keywords.csv` | 14, 15, 17, 18 against the user's own keyword, without Search Console |
| A Search Console CSV with query and page columns | `--gsc rows.csv` | 14, 15, 16 and the ranking by impressions (23) |
| A shown-title CSV (`url,shown_title`) the user filled in by looking at Google | `--shown shown.csv` | 22: how often Google rewrote their titles |

Getting query+page rows with no connection (the Search Console Performance export splits Queries
and Pages into separate sheets that cannot be joined, so one of these is needed):

1. **Looker Studio, for larger sites.** Create a report on the Search Console "URL Impression"
   data source, add a table with dimensions Query and Landing Page and metrics Clicks, Impressions
   and Average Position, then export the table to CSV. No Google Cloud project is needed, and the
   script reads the file, so the rows never pass through the conversation. Check the export row
   limit Looker Studio shows; if the table is cut off, filter it by site section and export
   several files.
2. **Search Console, one page at a time.** Performance, add a Page filter, export, and keep the
   Queries sheet. Good for the top 10-20 pages. Run once per file with `--gsc-page <url>`, or add
   a `page` column.
3. **Only the site-wide Queries sheet.** The script says it cannot pair queries with pages and
   instead lists big queries that no title or H1 on the site mentions (rule 16, site-wide). It never
   guesses a pairing.

With no Search Console data at all, the user still gets rules 1-13 and 17-21 for every page,
duplicate groups, and fixes ordered by how many rules failed (the report says plainly that this is
not a ranking by traffic upside).

### Connected mode (one connection: Search Console)

- **What:** the Google Search Console API through an open-source MCP server that runs on the
  user's machine: `mcp-server-gsc` by ahonn (MIT, runs with `npx`, read-only unless
  `GSC_ALLOW_WRITE=true`) or `mcp-gsc` by AminForou (MIT, runs with `uvx`). Do not suggest hosted
  versions of either: a third party would receive the site's data.
- **Why:** query+page rows for the whole property without manual exports.
- **Data sent:** the server talks to Google only. Rows it returns pass through this conversation
  (so they reach the agent's model provider); the Looker Studio CSV route keeps them out of it. The
  API has no charge; its quotas are far above what one audit uses.
- **Access:** both servers need the user's own Google Cloud credentials. The user does every
  Google step; the agent prepares.
  1. List what will be installed and what data moves; wait for a yes.
  2. With the yes, open the Google Cloud Console and the Search Console API page. Fill in the
     user's email only after a yes. Never type a password or accept terms.
  3. **OAuth (lowest setup for one audit):** the user creates a project, enables "Google Search
     Console API", sets the consent screen to External in Testing with themselves as a test user,
     and creates an OAuth client ID of type **Desktop app**, saving the JSON outside this folder
     (for example `~/.config/gsc/`), never inside a git repo.
     Then `npx mcp-server-gsc auth login --client-secret <file>` opens a browser where the user
     approves read-only access. The server saves that login at
     `~/.config/mcp-server-gsc/oauth-token.json`; `npx mcp-server-gsc auth logout` removes it.
     Google expires refresh tokens for apps left in Testing after 7 days, so a later audit may need
     the login again.
  4. **Service account (for repeat runs):** the user creates a service account and a JSON key, and
     in Search Console (Settings, Users and permissions) adds the service account email as a
     **Restricted** user. Google names the key file after the project (for example
     `project-abc123.json`), which no ignore rule catches, so save it outside this folder (for
     example `~/.config/gsc/`), never inside a git repo.
  5. Store only the file path in the local `.env` (`GOOGLE_APPLICATION_CREDENTIALS=...`). Never
     open, print or copy the JSON's contents.
- **Pull recipe:**
  1. `search_analytics` with `dimensions: "page"`, last 90 days, paging with `startRow` until
     page impressions drop under 100. Results come back sorted by clicks, so do not stop at a fixed
     row count: zero-click pages with many impressions are the ones this skill most wants.
  2. For those pages, `dimensions: "page,query"`, with `pageFilter` and
     `filterOperator: "includingRegex"` over batches of about 25 URLs (or one site section).
     Ask for about 200 rows per call: every row passes through the conversation, and a 250-row
     reply can already be too long to show. Keep a run to about 1,500 rows in total; for more,
     use the Looker Studio route so a script reads the file instead. If the server has its own
     CSV export tool, prefer it, since those rows never enter the conversation.
  3. Save the rows with `seokit.gsc.write_rows(rows, "gsc_rows.csv")` (columns
     `query,page,clicks,impressions,ctr,position`), then continue as in reduced mode. Whatever
     server returned them, write full page URLs (some servers shorten them to paths), `ctr` as a
     number such as `0.012` rather than `"1.2%"`, and `query` and `page` in their own fields. Do
     not hand the server's raw reply to the scripts.
- If the user says no, continue in reduced mode.

## Steps

1. Ask what the user has: a site URL, a URL list, pasted titles, a Search Console CSV, or
   willingness to connect Search Console. Ask for the brand name as it appears in titles.
2. Collect pages (skip for pasted titles):
   `python3 scripts/collect_headlines.py --site https://example.com --out headlines.json`
   or `--urls urls.txt` (lines that are not web addresses, such as a spreadsheet header, are
   skipped and reported). Add `--max-pages 1000` only if the user asks; `--include '^/blog/'` to
   limit to a section. If the output line says the page cap was hit, tell the user how many pages
   were not fetched.
3. Score:
   `python3 scripts/score_headlines.py --headlines headlines.json --brand "Acme" --gsc gsc_rows.csv --window-note "last 90 days" --out findings.json --csv findings.csv`
   Leave out the inputs the user does not have. If the brand was guessed, the script prints its
   guess; confirm it with the user if it looks wrong. With fewer than 10 titles it does not guess,
   so pass `--brand`.
4. Read `findings.json`. Start with `summary` (tiers, `not_checked`, `ranking_note`), then the
   `pages` list, which is already in fix order: tier A (100+ impressions, at least one failed rule),
   tier B (100+ impressions, warnings only), tier C (low or no data), then `ok`, then `excluded`
   (noindex, or a canonical pointing to another URL: their titles never show in search, so they get
   no fixes).
5. Apply judgment to tier A (or the top 20 when there is no Search Console data). Among pages with
   similar impressions, start with those tagged `near_top` (average position 1-10): a better title
   gains visits there fastest.
   - rule 2: is the title genuinely descriptive?
   - rule 12: does the page deliver what the title promises (an item count, "best", "tested")?
   - rule 16: for each entry in `ignored_queries`, does the page answer that query, or does it
     belong on another page? Never add a query to a title just because it appears.
   - rules 20 and 21: read the `info` items and confirm or dismiss them.
6. Draft a new title and H1 only for pages that need one: one primary keyword (the top query, or
   the user's keyword), in the first 35 characters, 60 characters or fewer, brand once at the end
   after a dash, no brackets. Say "leave it alone" when a page is fine. Write them to
   `proposed.csv` (`url,new_title,new_h1`) and re-check:
   `python3 scripts/score_headlines.py --headlines headlines.json --brand "Acme" --gsc gsc_rows.csv --candidates proposed.csv --out checked.json`
   Keep only proposals with `"accepted": true`. Rework a rejected one at most twice, using its
   `blocking` list; after that, say what the trade-off is.
7. Build the skeleton: `python3 scripts/build_report.py --findings checked.json --top 5 --out report.md`,
   then write the plain-language report on top of it (format below).

If the user asks for "power word", "emotional" or headline-score ratings, explain that the evidence
for those is missing (rules 24-27) and that the skill checks what Google and published studies
support instead.

## Rules

The rules, their sources and every cut-off are in [references/rules.md](references/rules.md).
Rule ids in the output are `R` plus the rule number (`R14` = rule 14). Cut-offs marked "our
heuristic" are adjustable; say so if the user questions one. Rules 24-27 are folklore and are
never scored.

## Report format

Lead with the answer. Define each term in one short clause the first time: title tag (the
clickable blue line in Google), H1 (the big heading at the top of the page), impressions (times the
page appeared in search), average position (where the page usually sits in Google's results; 1 is
the top), top query (the search people used most often to find the page), rewrite (Google showing
a different title than the one you wrote).

Never show rule ids (R04, R14) or tier letters to the user. Use the plain rule names that
`build_report.py` prints, and describe the groups as "pages with traffic and a clear problem",
"pages with traffic and smaller issues", "pages with little or no traffic data", "fine as they are"
and "kept out of search". The `not_checked` lines are already plain sentences; shorten them if
needed, but keep them in plain words.

1. **Start here:** the top 5 fixes in the order of `pages`. For each: the page, what is wrong,
   why it matters, the proposed change with its character count.
2. **Full table**, grouped by tier (from `report.md` or `findings.csv`).
3. **Duplicates** and **queries your headlines ignore**.
4. **Not checked, and why**, one line each, from `summary.not_checked`, in plain words.

Promise more visits from the same position, never a better ranking (rule 27). Say when a ranking
is by number of problems rather than traffic.

### Example

Input: a 482-page crawl plus a 90-day query+page export.

> **Start here (38 pages worth fixing; these five matter most)**
> 1. `/best-podcast-hosting/`: 14,200 impressions, average position 4. People find this page by
>    searching "best podcast hosting". Your title says "Podcast Platforms Compared" and your H1
>    says "Hosting Roundup", so neither uses those words. Try "Best Podcast Hosting 2026: 9 Hosts
>    Tested" (41 characters).
> 2. `/guides/seo-checklist/`: 9,100 impressions. The title is 83 characters; studies find Google
>    rewrites long titles more often, and around 60 is the safe length. It also has two H1s. Keep
>    one heading and shorten the title.
> 3. `/tools/` and `/tools/page/2/`: the same title on both. Give each its own.
>
> **Not checked:** whether each page delivers what its title promises is my reading, not a
> script's. I checked the 11 pages in the top group; the other 27 are listed for you to skim.
