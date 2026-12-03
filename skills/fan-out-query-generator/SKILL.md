---
name: fan-out-query-generator
description: Checks whether a site's pages answer the follow-up questions an AI search system (Google AI Overviews, AI Mode, ChatGPT search) is likely to ask around each target query. Takes a whole Search Console export or a list of target queries, labels intent, drafts typed sub-queries, maps each query to the page that earns it, flags competing pages, scores every page section answered, partial or missing with a quoted passage, and ranks the sections to add first. Use when someone asks for "query fan-out", "fan-out queries", "AI Overview content gaps", "what questions should this page answer", "topic coverage check", or wants a bulk or site-wide AI search coverage audit from Search Console data. Works from pasted queries, page URLs, pasted page text or a CSV export; an open-source Search Console MCP server is optional.
license: MIT
---

# Fan-out coverage

When someone searches in an AI search feature, the system quietly runs several related searches
(Google calls this "query fan-out") and builds its answer from pages that cover those follow-up
questions. This skill takes a site's top queries, works out the follow-up questions that make sense
for each one, checks whether the page that already earns the query answers them, and returns a
short, ranked list of sections to add, with a quoted passage as proof for every verdict. It runs on
data the user already has: Search Console, their own pages, and their own judgement about what they
can add from experience.

## Safety

- Before installing a package, adding an MCP server or connecting any service, list what it is, why this run needs it and what data it will receive, then wait for a yes. Ask again for each new item and each new run.
- Sign-ups: the agent may open the sign-up page and, after a yes, fill in the user's email. The user finishes the confirmation, Google sign-in and any terms checkbox; the agent then stores the key in the local `.env`. Never type, ask for or store a password; never accept terms for the user.
- Send the user's email, site data or files only to the service they just approved. Pages are fetched directly from the site being checked; nothing goes to the pack's authors.
- Keys live in a local, git-ignored `.env` file and are never printed or written to reports.
- If the user says no to a connection, continue in reduced mode.
- Full policy: SAFETY.md at the root of this pack.

## Modes

### Reduced mode (nothing installed, nothing connected)

Any one of these is enough for a full run:

| Input | What it gives |
|---|---|
| A `query,page,clicks,impressions` CSV | Best option. Real query-to-page mapping, competing-page flags, impressions to rank fixes. |
| Search Console UI export (Queries tab) | Target list ranked by impressions. Pages are matched by text. |
| Pasted target queries plus page URLs | Full run. Pages are matched by text. |
| Pasted page text, one `.txt`/`.md` per page, first line `URL: ...` | Coverage check with no fetching. The only route for pages that need JavaScript to show text. |
| Search Console Insights query groups (copy the trending-up groups) | Real topics people searched before your site appeared in AI Overviews or AI Mode. Use them as target queries (`--queries`). |

To get a query+page CSV without any connection: in Search Console, open Performance, filter by one
page, open the Queries tab and export. That is manual, so ask for it only for the 5-10 pages that
matter most. Pages are fetched with the pack's polite crawler (reads robots.txt, waits between
requests, stops at 500 pages). Comfortable for 20-50 queries and a few hundred pages.

### Connected mode (optional): Search Console through an open-source MCP server

Pulls real query+page pairs in one go. Offer it only when the user has no query+page data.

- Recommended: `ahonn/mcp-server-gsc` (npm `mcp-server-gsc`, MIT). Read-only unless
  `GSC_ALLOW_WRITE=true`; its `search_analytics` tool takes `dimensions`, up to 25,000 rows per call
  with `startRow` paging, and accepts `sc-domain:` properties. It answers in TSV unless asked for
  JSON.
- Alternative for Python users: `AminForou/mcp-gsc` (MIT, run with `uvx`), read-only by default.

Both need the user's own Google Cloud project with the Search Console API turned on. The lowest-setup
route is an OAuth "Desktop app" client:

1. List what you want to connect (the MCP server and the user's Search Console property), why
   (real query-to-page data), what gets installed (this downloads and runs the npm package
   `mcp-server-gsc` with `npx`), and where the data goes (Search Console rows stay on this
   machine). Wait for a yes.
2. Open `console.cloud.google.com`. The user signs in; you never type or store a password.
3. The user creates a project, turns on the Search Console API, creates a Desktop-app OAuth client,
   accepts any terms themselves, and downloads the client JSON. Save it outside any git repository
   (for example in the home folder) so it is never committed.
4. Run the server's sign-in command from its README (at the time of writing
   `npx mcp-server-gsc auth login --client-secret <path>`). The user approves Google's consent
   screen in their own browser. The server keeps its sign-in token in `~/.config/mcp-server-gsc/`
   (outside this project, readable only by the user). This is the one exception to keeping keys in
   `.env`: the server manages that file itself. Remove it with `npx mcp-server-gsc auth logout`.
5. Add the server to the MCP config only after a second yes.
6. Call `search_analytics` with `dimensions: "query,page"`, `responseFormat: "json"`,
   `rowLimit: 25000` and dates covering the last 3 months. While `meta.hasMore` is true, call again
   with `startRow` set to `meta.nextStartRow`. Save each response to a file, then run
   `python3 scripts/save_gsc_rows.py --json rows_page1.json rows_page2.json --out gsc_rows.csv`
   and continue as in reduced mode with that file. The script also reads the server's default TSV
   output and catches a swapped dimension order; if it says query and page look swapped, pass
   `--dims page,query`.

Quota numbers and whether Google asks for app verification change over time; read Google's current
Search Console API docs and tell the user what they say rather than quoting numbers from memory. If
any step fails or the user declines, continue in reduced mode. No other connection is used: no
keyword-volume tool, no PageSpeed, no headless browser.

## Steps

All scripts are in `scripts/`, need only Python 3.9+, and print a one-line reason when an input is
wrong. Work in one folder per run; file names below are suggestions.

1. **Collect inputs.** Ask for a Search Console export or a query list, plus page URLs or pasted
   text. Ask for brand terms to exclude. Offer connected mode only if there is no query+page data,
   following the Safety block. Ask the user to confirm the site is included in generative AI
   features in Search Console settings (rule 10); scripts cannot see that setting.
2. **Plan targets.**
   `python3 scripts/plan_targets.py --gsc gsc_rows.csv --top 50 --exclude-brand "acme" --out targets.json`
   (or `--queries list.txt --pages urls.txt`, or `--text-dir pasted/`). Read `targets.json`.
   Glance at every intent label (one line per target) and correct any that do not match the page,
   not only `mixed` ones; the labels come from word patterns and can misfire. Edit `intent`,
   `allowed_types`, `allow_comparison`, `allow_pricing` and `freshness` to match. A bare product or brand name ("widget transcription")
   has no pattern to match and comes out `informational`; if the mapped page is a review or a deal
   page, change it to `commercial` and add `comparison` (and `recency` with `freshness: true`) to
   `allowed_types`. Mention any `mapping_note` to the user, and tell them about every URL in
   `page_problems` (a 404 or blocked URL in their list means that query is checked against the
   wrong page or none).
3. **Draft sub-queries.** For each target write `drafts.json`:
   `{"targets": [{"query": "...", "subqueries": [{"text": "...", "type": "implicit need"}], "skipped": {"comparison": "why"}}]}`.
   Use only the types in that target's `allowed_types`; skip a type rather than force it (rule 2).
   Write sub-queries a person would really ask next, not keyword variants. Then run
   `python3 scripts/check_subqueries.py --targets targets.json --subqueries drafts.json --out subqueries.json`.
   Read `rewritten`: if a year is part of a product or version name (Excel 2016, Windows 2000), put
   it back. Fix anything in `rejected` that should stay, add a type to each `needs_type` query that shares
   the target's intent (drop the rest; to keep one, add it to `drafts.json` with
   `"source": "gsc"` and a type), and re-run until clean. `gsc_rewordings` lists the user's own
   queries that are just another wording of the target; they need no action. Every target needs
   drafts: one with none is reported as not checked.
4. **Check pages.**
   `python3 scripts/audit_pages.py --pages-from targets.json --out pages.json`
   (`--text-dir pasted/` for pasted text). Tell the user about blockers and JavaScript pages first;
   for a JavaScript page, ask them to paste its text and re-run with `--text-dir`. A page marked
   `thin` with the note "short page" may also be hiding text behind JavaScript: ask the user
   whether it looks longer in a browser before calling it thin.
5. **Score.**
   `python3 scripts/score_coverage.py --subqueries subqueries.json --pages pages.json --targets targets.json --out candidates.json`.
   Read every cell's quoted passage and decide `answered`, `partial`, `missing` or `cannot_judge`
   (rule 12). Copy `candidates.json` to `judged.json`, set `status` on each cell, keep or correct
   `evidence`, and for every partial or missing cell on a page that should own the answer add
   `fix: {page, suggested_heading, answer_in_one_line, first_hand_material}`. Write
   `"first_hand_material": "skip"` when the user has nothing original to add (rule 18).
   `answer_in_one_line` uses only facts already on the page, from the user, or from a source you
   cite; otherwise write a placeholder such as "[your current price range]". Never invent test
   results, prices or quotes (F7). Keep each `evidence.excerpt` copied from the page, at most 40
   words: the report demotes a paraphrased or made-up quote to missing (rule 14).
6. **Build the report.**
   `python3 scripts/build_report.py --targets targets.json --subqueries subqueries.json --pages pages.json --judged judged.json --gsc gsc_rows.csv --out-json report.json --out-csv matrix.csv`.
   Write the report below from `report.json`. Never tell the user to put a generated sub-query on
   the page word for word (rule 1). Read `warnings` first: fill in any gap that has no fix and
   re-run, and tell the user about any target that was not checked. Check `demoted`: a cell whose
   quote was not found on the page was counted as missing; fix the quote or accept the verdict.
7. **Close.** Give the `rerun_on` date, explain how to measure the change in Search Console
   (`fixed_text.measure`, rule 21), and promise no citations. Where Search Console shows the
   Generative AI performance report for the site, point the user to it as the place to see AI
   Overview and AI Mode traffic change.

## Rules

Apply `references/rules.md` when judging: rules 1-23 cover generating, mapping, checking, judging
and fixing; F1-F8 list advice this skill never gives. The ones that matter most while judging: a
verdict needs a quoted passage (14), shape beats word overlap (13), sections before new pages
(16, 17), and name what only the user can add or say skip (18).
Do not suggest structured data, llms.txt files or cutting content into small chunks (F1, F2).
Google says it does not need any of them for its AI features.

## Report format

Plain language, for a content marketer. Define an SEO term in one clause the first time it appears.
Use `report.json` fields in brackets.

1. **Bottom line**, three lines: how many queries and pages were checked [summary], the headline
   gap for the biggest query [per_target], and "this is a modelled sample, not Google's own list".
2. **Fix these first**, top 5 [fix_first]: page, section heading to add, the one-line answer, what
   only the user can supply, and the current status. Include up to two "skip this one" items from
   [skipped] so the user sees what was left out on purpose.
3. **Check before you edit** [tier0, check_first]: pages that cannot appear in AI features and why,
   JavaScript pages to paste, competing pages (pick one owner), thin or near-duplicate pages, stale
   years.
4. **Coverage by page** [coverage_by_page]: one line per page with a percentage bar. Say once:
   coverage = share of follow-up questions the page answers, with partial answers counted as half.
5. **Full matrix**: attach `matrix.csv` (filter by type or status).
6. **What this list is** [fixed_text.sample, fixed_text.variance] and **how to measure it**
   [fixed_text.measure]. State that the weights and cut-offs are this skill's defaults [ranking].
7. **Next check** [rerun_on].

Only mention a new page when [new_page_candidates] lists one, and quote its reason.

### Example

Input: a Search Console query+page export for a podcast software site, brand "acme" excluded.

> **Bottom line.** I checked 24 of your top queries against 11 pages. Your podcast transcription
> software page (the page Google already shows for that search) answers 6 of 11 follow-up questions
> an AI search system might ask. The biggest gap is cost. This is a modelled sample, not Google's
> own list.
>
> **Fix these first**
> 1. **/podcast-transcription/** (4,200 impressions for this topic). Add a section "What it costs
>    per episode" that opens with your current price range, then your own plan screenshots.
>    *Missing.*
> 2. Same page: add "Does it handle two speakers?" with a test on one of your recordings.
>    *Partial: one line, no result.*
> 3. **/best-transcription/** also earns "transcribe podcast episode" (70% / 30% split). Pick which
>    page owns it before adding anything. *Competing pages.*
> 4. Skip "transcription for court hearings": nothing first-hand to add.
> 5. **/transcribe-audio/** only shows its text after JavaScript runs. Paste its text and I will
>    check it.
>
> Next check: 2027-03-03. To see if it worked, compare the page in Search Console's Performance
> report for four weeks before and after the edit. Nothing here guarantees an AI answer will cite
> you.
