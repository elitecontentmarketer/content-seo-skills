# SERP responses and the observations contract

Scripts never call a SERP API. The agent sends the requests in `requests.json` (after the user's
yes), saves each raw response as one JSON file, and `aio_ingest.py` normalises them.

## Sending requests

### DataForSEO (primary)

- Server: DataForSEO's MCP server (`github.com/dataforseo/mcp-server-typescript`, npm
  `dataforseo-mcp-server`, Apache-2.0). Version 3 exposes `docs_index`, `docs_list_sections`,
  `docs_search` and `api_request`; the older per-endpoint tools are deprecated. It also has a CLI
  mode (`docs`, `request`).
- Auth: OAuth on the hosted server, or `DATAFORSEO_LOGIN` and `DATAFORSEO_PASSWORD` in the local
  `.env` for stdio/CLI. `DATAFORSEO_PASSWORD` is the **API password** shown on the API-access page,
  a generated credential that is not the account password.
- Endpoint: `POST /v3/serp/google/organic/live/advanced`, one task per query, with the parameters
  in `requests.json`: `keyword`, `location_code`, `language_code`, `device`, `depth: 20`,
  `load_async_ai_overview: true`.
- With `api_request`, pass `noAiMode: true` so the full response (including the `ai_overview` item
  and its references) comes back, not the trimmed `.ai` form. *Confirm in the first trial run.*
- Cost guide: a live run on 2026-12-03 (US, desktop, depth 20, async overview on) cost $0.0035 to
  $0.0055 per query. The scripts budget $0.006 as the worst case, so a $1 starter credit covers roughly 160 to 280
  checks. Never promise more.

### SerpApi (secondary; to confirm in a trial)

- `GET https://serpapi.com/search.json?engine=google&q=...&gl=us&hl=en&device=desktop&num=20` with
  `api_key` from `.env` (`SERPAPI_KEY`).
- If `ai_overview` contains a `page_token` (and `serpapi_link`) instead of text, request
  `engine=google_ai_overview&page_token=...` **at once**: the token expires within a minute.
  Save both as `{"initial": <first response>, "followup": <second response>}`.
- Its starter plan gives 250 searches a month. Whether that plan includes AI Overview data is not
  confirmed; check in a trial before recommending it.

## Fields read

| Meaning | DataForSEO | SerpApi |
|---|---|---|
| Success | top-level and task `status_code == 20000` | `search_metadata.status == "Success"`, no `error` |
| Keyword | `tasks[0].result[0].keyword` or `tasks[0].data.keyword` | `search_parameters.q` |
| Async requested | `tasks[0].data.load_async_ai_overview == true` | token followed successfully, or no `ai_overview` key at all |
| Overview | item with `type == "ai_overview"` in `result[0].items` | `ai_overview.text_blocks` / `ai_overview.references` |
| References | `ai_overview.references[].url` and `ai_overview.items[].references[].url` | `ai_overview.references[].link` |
| Organic rank | `items[type=organic].rank_group`, `.url` | `organic_results[].position`, `.link` |
| Country | `data.location_code` (2840 = us, mapped back) | `search_parameters.gl` |
| Language | `data.language_code` | `search_parameters.hl` |
| Device | `data.device` | `search_parameters.device` (default desktop) |
| Checked at | `result[0].datetime` | `search_metadata.created_at` |

*Confirmed in a live run on 2026-12-03* (direct HTTP POST, full response): the async flag is echoed
as `tasks[0].data.load_async_ai_overview: true`; the overview item carries `asynchronous_ai_overview`,
`markdown`, `items` and `references`; each reference has `source` (site name), `domain`, `url`,
`title` and `text`. Still unconfirmed: whether the MCP `api_request` with `noAiMode: true` returns
the same shape.

**Google redirect links.** In that run most references and every organic result came back as
`https://google.com/goto?url=...` with `domain: "google.com"`, hiding the real page. `aio_ingest.py`
never counts google.com as a cited site. It recovers what it can: a reference whose `title` equals an
organic result's title takes that result's site from its `breadcrumb` (`https://www.site.com › ...`).
The rest are kept as `hidden_sources` ({source, title, host}). When the user's page is not among the
readable references and some are hidden, `user_citation` is `unknown` (or `site_cited_page_unknown`
when a hidden reference's site name or breadcrumb host matches the user's site), never `not_cited`.
Organic results behind a redirect link have `url: null` and a `host`, so `user_rank` can stay empty
even when the site ranks.

**Resolving them.** Google limits these links per results page; DataForSEO's Live and High Priority
tasks resolve about half (Standard Priority resolves all but is slower). Their
`POST /v3/appendix/goto_url_converter` takes `[{"goto_urls": [...]}]`, up to 100 links, and returns
`tasks[0].result` as `[{goto, url}]` (the `url` may carry a `#:~:text=` fragment, which is dropped).
In a test on 3 live queries it resolved all 85 hidden links for $0.001 and cut "could not tell"
from 3 queries to 0. `aio_goto.py` builds the requests; `aio_ingest.py --goto` swaps every resolved
link in before reading the response, so organic ranks come back too.

## observations.json (written by aio_ingest.py)

```json
{
  "provider": "dataforseo",
  "site": "example.com",
  "checked_on": "2026-12-03",
  "counts": {"present": 2, "absent": 1, "unknown": 2, "checked": 5, "cited": 1,
             "domain_cited_other_page": 1, "stale": 0},
  "observations": [{
    "query": "what is a content brief",
    "status": "present | absent | unknown",
    "label": "observed | unknown",
    "evidence": ["present on 2026-12-02, us, en, desktop"],
    "conditions": {"country": "us", "location_code": 2840, "language": "en", "device": "desktop",
                   "checked_at": "2026-12-02", "stale": false},
    "cited": [{"url": "...", "domain": "example.com", "normalised": "example.com/blog/content-brief"}],
    "user_citation": "cited | domain_cited_other_page | site_cited_page_unknown | unknown | not_cited | n/a",
    "user_page_cited": "https://example.com/blog/content-brief/",
    "user_rank": 14,
    "cited_outside_top10": true,
    "citation_wording": "cited, ranking 14",
    "bucket": "Medium",
    "check": "priority | validation | null"
  }],
  "validation": {"High": {"present": 4, "checked": 6, "verdict": "enough to read"}, "Medium": {}, "Low": {}}
}
```

`cited_outside_top10` is information only (rules 6 and 19); the report never frames it as a warning.
