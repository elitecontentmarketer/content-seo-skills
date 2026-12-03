---
name: ai-overview-checker
description: Scores every query in a whole Search Console export for AI Overview likelihood, checks which of my pages are cited in AI Overviews with an optional live check, and ranks the pages that lost clicks at steady rank, in bulk. Use when someone asks "which of my keywords trigger AI Overviews", "which of my pages are cited", "why did I lose clicks when my ranking held", "are AI Overviews taking my traffic", or wants an AI Overview audit of a site, a keyword list or a Search Console export. Also checks whether pages can be cited at all (noindex, nosnippet, robots.txt). Works from pasted keywords or CSV exports with nothing connected; a live SERP check through an approved DataForSEO or SerpApi account adds observed results.
license: MIT
---

# AI Overview checker

Takes a whole Search Console export (or a pasted keyword list), scores each query for how likely it
is to show an AI Overview (the AI-written answer box above Google's results), finds the pages that
lost clicks while their ranking and demand held steady, flags pages that cannot be cited at all,
and, if the user approves a live check, confirms which searches really show an overview and whether
the user's pages are cited. Output is a short plain-language note with the top five pages first.

## Safety

- Before installing a package, adding an MCP server or connecting any service, list what it is, why this run needs it and what data it will receive, then wait for a yes. Ask again for each new item and each new run.
- Sign-ups: the agent may open the sign-up page and, after a yes, fill in the user's email. The user finishes the confirmation, Google sign-in and any terms checkbox; the agent then stores the key in the local `.env`. Never type, ask for or store a password; never accept terms for the user.
- Send the user's email, site data or files only to the service they just approved. Pages are fetched directly from the site being checked; nothing goes to the pack's authors.
- Keys live in a local, git-ignored `.env` file and are never printed or written to reports.
- If the user says no to a connection, continue in reduced mode.
- Full policy: SAFETY.md at the root of this pack.

## Modes

**Reduced (nothing connected, fully useful).** Inputs, any of: a pasted keyword list; a Search
Console queries CSV; a query+page CSV; two query+page CSVs (before and after); the Search Console
"Generative AI" performance report export (page level, no queries); a list of page URLs. It
delivers: a High / Medium / Low likelihood per query with the evidence; branded and tiny queries
listed separately; pages and queries that lost clicks, split into ranking loss, demand change and
click loss at steady rank; pages that cannot be cited until fixed; the AI report joined on page;
and a short list of queries most worth a live check later. Nothing here is "observed"; it is all
"likely", and the report says so.

**Connected A: Search Console MCP (optional).** An open-source Search Console MCP server the user
signs in to themselves saves the export step. Pull two equal periods with query and page, save
each with `seokit.gsc.write_rows`, and continue as in reduced mode. It tells you nothing about AI
Overviews directly, and the Generative AI report is still a manual export from the Search Console
interface.

**Connected B: live SERP check (the only way to observe an overview).**
- Primary: DataForSEO through its open-source MCP server (npm package `dataforseo-mcp-server`,
  Apache-2.0; tool `api_request`) or `curl` from Bash. New accounts get a $1 starter credit with no card; live checks cost $0.0035 to
  $0.0055 per query (seen 2026-12-03), so the credit covers roughly 160 to 280 checks.
- Secondary: SerpApi, whose starter plan has 250 searches a month. Whether that plan returns AI
  Overview data is still to confirm in a trial, so offer DataForSEO first.
- Scripts never talk to these services. The agent sends the requests from `requests.json` and saves
  the raw responses; `aio_ingest.py` reads them offline. Field details: [serp_schema](references/serp_schema.md).

## Steps

Scripts live in `scripts/`. Run them with `python3`; each has `--help`. Keep working files in one
folder per run (here `run/`).

1. **Gather inputs.** Ask for: the Search Console export(s), the brand names to exclude (including
   misspellings and the domain), country, language, device, and how many days each export covers.
   If they have no export yet, explain the route: Search Console > Performance > Search results >
   set dates > Queries (or add a Page filter) > Export. For a before/after comparison they export
   two periods of equal length. The Generative AI report is a separate export (Performance >
   Generative AI) with pages only; it never lists queries.

   Save the files as `run/before.csv` and `run/after.csv` (one export only: save it as
   `run/after.csv`), the Generative AI export as `run/ai_report.csv`, and a URL list as
   `run/urls.csv`. The scripts read UTF-8, UTF-16 and Excel's plain CSV, and decimal commas.

2. **Score and filter.** Score `run/after.csv` (it holds the searches as they are now).
   `python3 scripts/aio_prepare.py --queries run/after.csv --brand "acme,acme inc" --period-days 90 --check-budget 50 --out run/prepared.json --requests-out run/requests.json`
   Read `run/prepared.json`. Then assign a topic to the kept queries where one clearly applies
   (hobbies, science, health, sports, law, politics, beauty), write `run/topics.json` as
   `{"query": "topic"}`, and re-run with `--topics run/topics.json`. Topic effects are weak; skip
   queries where you are unsure. Read `dropped` and mention the counts; read `warnings` (a capped
   export of exactly 1,000 rows means the tail is missing).

3. **Check the pages can be cited.** With a query+page export or a Pages export:
   `python3 scripts/aio_pages.py --pages run/after.csv --limit 300 --out run/eligibility.json`
   (or `--pages run/urls.csv`). A queries-only export has no pages; the script refuses it, so ask
   for a Pages export or a list of URLs instead. Only fetch sites the user owns or may check.
   Pages with `eligible: false` go to the top of the report: no content change helps until they
   are fixed. `eligible: "unknown"` means the check
   could not tell (the server refused the checker, a PDF, a temporary error); list those under
   "not checked", never as blocked.

4. **Compare periods (reduced finish).** With two exports:
   `python3 scripts/aio_compare.py --before run/before.csv --after run/after.csv --before-days 90 --after-days 90 --prepared run/prepared.json --eligibility run/eligibility.json --ai-report run/ai_report.csv --out run/compare.json --csv-out run/pages.csv`
   If it refuses unequal periods, ask for matching exports rather than forcing it. Then
   `python3 scripts/aio_report.py --prepared run/prepared.json --compare run/compare.json --eligibility run/eligibility.json --out run/report_data.json`
   and write the report (step 6).

5. **Offer the live check.** Show this block, filled in, word for word, then wait:
   > To check live results I would send **only this list of N queries** (plus country, language
   > and device) to DataForSEO. Estimated cost: $X of your $1 credit. Nothing else leaves your
   > machine. OK to run?

   N and $X come from `prepared.json` (`check_list`, `estimated_cost_usd`). Never exceed the
   user's stated cap; the default is 50. On a yes:
   - **No account yet:** follow the Safety sign-up rule. Give the user the sign-up link,
     `https://app.dataforseo.com/register`, or after a yes open it in their own default browser
     (`open` on macOS, `xdg-open` on Linux, `start` on Windows); never in a headless session, which
     the user cannot see or finish. If you are driving that page, fill in only their email, and only
     after a yes. The user completes the email confirmation or Google sign-in and any terms
     checkbox, then opens the API Access page in the dashboard. They either add
     `DATAFORSEO_LOGIN=` (their API login, usually the account email) and `DATAFORSEO_PASSWORD=`
     (the generated API password) to `.env` themselves, or paste the API login and generated API
     password to you and you write them there. That API password is a generated key, separate from
     the account password, which you never type, ask for or store.
   - **Where the key goes:** `.env` in the folder the user runs the skill from (the project root,
     next to `run/`). Before writing it, check that `.gitignore` in that folder lists `.env` (and
     `run/`); if not, add the lines and tell the user in one line ("I added .env to .gitignore so
     the key is never committed"). Never print the file or the key.
   - **Connecting the MCP server** is itself an install: name it (npm `dataforseo-mcp-server`,
     Apache-2.0, run with `npx`), say why (to send the approved queries) and what it receives (the
     query list, country, language, device and the API login from `.env`), and get a yes first.
   - Send each task in `run/requests.json` one at a time and save each response untouched as
     `run/raw/<n>.json`. From Bash this keeps the 40 to 70 KB responses out of the conversation:
     write the task to `run/req_<n>.json` as a one-item list. Keep the login off the command line
     (other programs can read it from the process list) and out of any file other than `.env`:
     load `.env` into the shell (`set -a; . ./.env; set +a`), then pipe the login to curl's config
     reader on stdin, since `printf` is a shell builtin and never shows in the process list:
     `printf 'user = "%s:%s"\n' "$DATAFORSEO_LOGIN" "$DATAFORSEO_PASSWORD" | curl -s -K - -H 'Content-Type: application/json' -d @run/req_<n>.json https://api.dataforseo.com/v3/serp/google/organic/live/advanced -o run/raw/<n>.json`. The MCP `api_request` tool (with
     `noAiMode: true`) also works but puts every full response in the conversation. For SerpApi,
     follow any `page_token` immediately and save `{"initial": ..., "followup": ...}`.
   - DataForSEO sometimes hides cited pages behind Google redirect links (`google.com/goto?url=`).
     Turn them back into real pages before reading the results: `python3 scripts/aio_goto.py --raw run/raw --out run/goto_req`
     writes one request file per 100 links (it says when there are none). Tell the user the cost
     (about $0.001 per file, same DataForSEO account, only those links are sent), run
     `mkdir -p run/goto`, and send each file the same way to `https://api.dataforseo.com/v3/appendix/goto_url_converter`, saving each
     response as `run/goto/<n>.json`. Each takes 40 to 60 seconds; use `--max-time 300`.
   - `python3 scripts/aio_ingest.py --raw run/raw --provider dataforseo --prepared run/prepared.json --pages run/after.csv --goto run/goto --out run/observations.json`
     (leave out `--goto` if no links were hidden or the user said no)
     and use `--pages run/urls.csv` when the export has no page column. A failed request (for
     example a login error) is kept as "unknown" with its reason; the other responses still count.
   - Re-run `aio_compare.py` with `--observations run/observations.json`, then `aio_report.py`
     with `--observations` too.

6. **Write the report** from `run/report_data.json` only, so every number traces to one file. Save
   it as Markdown and run `python3 scripts/aio_lint.py --report run/report.md --observations run/observations.json`
   (drop `--observations` if no live check ran). Fix every line it flags before handing it over.

## Rules

Apply [the rules](references/rules.md) when judging; they carry the sources. The ones that shape
the wording most:
- "Likely" until a live check sees it (rule 1). Never write that a search "has" an overview
  without an observation, and never "X% of your clicks" (rule 24).
- Ranking loss and demand change are explained first; only steady-rank, steady-demand losses can
  point to an AI Overview, and Low-likelihood rows never do (rules 21 to 24).
- No `llms.txt`, "AI schema" or "optimising for AI": Google says none is needed (rule 5).
- Being cited while ranking outside the top 10 is normal, so report it as information (rule 6).
- `user_citation: unknown` means some cited sources stayed hidden behind Google redirect links
  (the converter step was skipped or could not resolve them); say
  "could not tell whether you are cited", never "not cited".
- Every suggestion is a test; Google promises no citation (rule 25).

## Report format

Order: bottom line, the five pages that matter most, one-line caveats, then the full table (the
CSV from `--csv-out`). Define each term once, inline. Say "probable (inferred)", "possible" or
"confirmed (observed, date, country, device)" on every page line.

The script output uses technical names. On first mention in the report, explain each one this way:
- robots.txt: the site's file that tells search engines which addresses they may not crawl
- noindex: a tag that tells Google not to list the page
- nosnippet / max-snippet: tags that stop or limit Google quoting the page's text
- data-nosnippet: a marker that keeps the wrapped text out of Google's quotes
- canonical: the one address Google is told to treat as the real version of the page
- X-Robots-Tag: the same instructions as the tags above, sent by the server instead of the page
- CTR (click-through rate): the share of searchers who saw the result and clicked it

Example (synthetic numbers):

```
AI Overview check, example.com, 90 days vs the 90 days before

Bottom line: 4 pages lost 1,240 clicks on searches where rank stayed put and demand held,
and where an AI Overview (the AI-written answer box above the results) is likely. For 2 of
those I confirmed one live. Fix the 3 pages that cannot be cited at all first.

3,812 queries read | 2,940 kept | 212 High | 18 checked live, 11 showed one | 3 pages blocked

Fix first (cannot be cited until fixed)
1. /guides/podcast-hosting/ - tagged noindex (Google is told not to list it).
   Remove the tag; no content change will help until you do.

Pages that lost the most clicks (rank steady, demand steady)
1. /blog/what-is-a-content-brief/  lost 410 clicks.  Confirmed AI Overview (observed,
   2026-12-02, US, desktop). You are cited, ranking 14. Keep the answer; add a reason to
   click, such as a template.
2. /blog/how-to-repurpose-a-webinar/  lost 330 clicks.  Probable (inferred): a how-question
   of 7 words. You are not cited; another page on your site is. Test a more direct answer.

Not AI Overview losses (do not act on these)
- 6 pages dropped from position 3 to 9: ranking, not an AI box.
- 9 queries changed demand by more than 30% (season or news), so their click-through rate
  (CTR, the share of searchers who clicked) cannot be compared fairly.

How reliable is this
- Observed = a live check ran on that date and place. Likely = scored from wording, not
  seen. Unknown = the check failed. "No overview" means only that none was seen in that check.
- In my sample, High queries showed one in 8 of 11 checks, Medium 3 of 7, Low 0 of 4
  (too few to judge).
- Google gives no promise that any edit earns a citation. Treat each suggestion as a test.
```

Copy the `caveats` from `report_data.json` into "How reliable is this" in one line each.
