# Rules: AI Overview checker

Numbered so scripts, tests and the report can point at them. "Rule of thumb" marks a threshold this
pack chose; everything else carries a source. Re-check the sources marked *re-check each release*.

## What can and cannot be known

1. **Only a live check observes an AI Overview.** Everything derived from wording, length, topic or
   Search Console numbers is "likely", never "has". Every judgment carries a label: `observed`
   (a live check ran, with date, country, language, device), `likely` (scored, not seen) or
   `unknown` (the check failed). A label is never upgraded without new evidence.
2. **Search Console's Generative AI performance report is page-level.** It shows clicks,
   impressions and CTR by page, country, device and date for AI Overviews and AI Mode; it has no
   query dimension. It is exported from the UI and the usual 1,000-row limit applies. Data starts
   18 May 2026. Values shown as "~" or "-" export as zero.
   Source: Google Search Console Help, "Generative AI performance report (Search)",
   support.google.com/webmasters/answer/16984139; Google Search Central blog, June 2026.
   *Re-check each release.*
3. **No query-level AI data exists in Search Console.** Never infer which queries showed an overview
   from the generative AI report; join it to other data on page only. AI feature traffic is also
   counted inside the normal Web search totals, so the main performance report cannot separate it.
   The Search Analytics API did not expose the generative AI report when this skill was written.
   *Re-check each release.*

## Can the page be cited?

4. **Eligibility comes first.** To appear as a supporting link in AI features a page must be indexed
   and eligible to be shown in Google Search with a snippet. So: final status 200, not blocked for
   Googlebot in robots.txt, no `noindex` (meta tag or `X-Robots-Tag` header), no `nosnippet` and no
   `max-snippet:0`. `data-nosnippet` keeps the wrapped text out of quotes; a very small
   `max-snippet` limits them. A canonical pointing elsewhere means Google may pick another URL.
   Thresholds used: `max-snippet` under 50 characters warns; `data-nosnippet` over 30% of the main
   text warns, over 70% fails (rules of thumb). When several `max-snippet` values appear, `-1` (no
   limit) is ignored and the smallest real limit counts.
   robots.txt is read the way Google documents it, not with Python's parser (whose answers change
   with the Python version): the most specific user-agent group that names Googlebot, else `*`;
   the longest matching rule wins and allow wins a tie; `*` and a trailing `$` are supported; a 4xx
   robots.txt means no rules; a 5xx, 429 or no answer means "unknown". The rules are applied to the
   requested address and to every redirect hop, because Google checks each address it is sent to.
   A redirect loop, or more than 10 redirects in a row (Googlebot's limit), means Google never
   reaches a page. Pages over 5 MB are read only up to 5 MB, and the report says so.
   Source: Google Search Central, "How Google interprets the robots.txt specification",
   developers.google.com/search/docs/crawling-indexing/robots/robots_txt; "Redirects and Google
   Search".
   Source: Google Search Central, "AI features and your website",
   developers.google.com/search/docs/appearance/ai-features; "Robots meta tag, data-nosnippet, and
   X-Robots-Tag specifications".
5. **No special optimisation exists.** Google states there are no additional requirements to appear
   in AI Overviews and no special AI text file or markup is needed. Do not recommend `llms.txt`,
   "AI schema" or "optimising for AI". Normal advice applies: a clear, direct answer people can use.
   Source: Google Search Central, "AI features and your website".
6. **Being cited from outside the top 10 is normal.** In a 2026 measurement study, 29.8% of domains
   cited in AI Overviews did not appear in the first-page results. A citation while ranking 14 is
   informational, not a problem to fix.
   Source: Xu, Iqbal, Montgomery, "Measuring Google AI Overviews: Activation, Source Quality, Claim
   Fidelity, and Publisher Impact", arXiv:2605.14021 (ACM IMC 2026); Washington University in
   St. Louis summary, 29 Sep 2026.

## Likelihood from wording (a ranking aid, not a probability)

7. **Questions trigger overviews far more often.** In the same study (55,393 trending queries,
   13 March to 21 April 2026), 13.7% of all queries showed an AI Overview, rising to 64.7% for
   question-form queries (n=4,198) against 9.5% for non-questions (n=51,195). Rate by first word
   (Table 4, n = queries): how 84.3% (535), has 80.5% (87), why 73.4% (139), when 72.6% (431),
   are 68.1% (72), where 65.5% (1,092), what 60.6% (663), is 55.5% (533), who 47.9% (353),
   did 39.8% (211). Even the lowest runs about 4 times the non-question rate.
   Words with fewer than 50 queries are too thin to use alone: can 97.1% (35), was 50.0% (32),
   does 100% (12), which 100% (2), do 100% (1). They, and question words the table does not list
   (should, will and similar), get the pooled question-form rate of 64.7%; the evidence string
   shows the word's own rate and n. Points are about 0.53 to 0.55 times the rate (rule of thumb).
   Contractions and hyphens count as their word: "what's" as what, "how-to" as how.
   Any question-form query scores at least Medium (rule of thumb), because questions as a group
   show an overview about 7 times as often as other queries.
   Caveat to repeat in the report: the sample is trending queries, which skew towards news and
   questions, so treat the buckets as a ranking, not a forecast.
   Source: arXiv:2605.14021 v2, Table 4 (checked 2026-12-03). *Re-check each release.*
8. **Longer queries trigger overviews more often.** Rate by word count, all queries: 1 word 10.0%,
   2 words 3.4%, 3 words 13.0%, 4 words 20.0%, 5 words 33.9%, 6+ words 58.1%. For non-question
   queries the rate rises from 9.9% at one word to 38.7% at six or more.
   **The score adds the first-word points and the word-count points.** Those are two separate
   rates from the same sample, not independent effects, and questions tend to be longer, so part
   of the question effect is counted twice. That is why the score is a ranking aid only: read it
   as an order, never as a size or a probability.
   Source: arXiv:2605.14021 v2, Table 5 (checked 2026-12-03).
9. **Topic matters, weakly.** Hobby and leisure 46.1%, science 39.9%, law and government 9.6%,
   political 7.5%, with health, sports and beauty/fashion also differing. Applied as small nudges
   (hobbies +10, science +8, health +4, sports -8, law/government -8, politics -10,
   beauty/fashion -12), assigned by the agent's judgment and marked "weak": one study, one period.
   Source: arXiv:2605.14021; university summary.
10. **Search intent gets no number.** No verified study gives informational, commercial,
    navigational or transactional intent a measurable effect that this skill could rely on. Intent
    is a label for sorting only; it never changes the score.

## Which queries to look at

11. **Drop branded queries.** Searches for the user's own brand are navigational; the user's site
    normally ranks first and an overview there says little about content. They are listed, not
    hidden. (Judgment.)
12. **Drop tiny queries.** Fewer than 100 impressions per 90 days (scaled to the export's length)
    is too little to read a CTR change from. Listed, not hidden. (Rule of thumb.)
13. **Test the guess.** When the live budget allows (30 or more checks), part of it goes to a random
    sample across High, Medium and Low, so the hit rate per bucket is real. Hit rates are reported
    as counts ("8 of 11"), never extrapolated; under 5 checks in a bucket is "too few to judge".
14. **Labels in the report:** "confirmed AI Overview (observed)", "probable (inferred)" for High,
    "possible" for Medium. Low-likelihood rows are never labelled AI. Question-form queries are
    never Low (rule 7).

## Live checks

15. **Ask before sending anything.** Show the exact query list, country, language, device and the
    worst-case cost; wait for a yes. A yes covers that run only. Default cap: 50 queries.
16. **Absent needs proof.** AI Overviews often load after the page. "Absent" is recorded only on
    a clean success. DataForSEO: absent when the request echo shows `load_async_ai_overview: true`
    and no overview came back. SerpApi: absent when the response has no `ai_overview` block at all
    (there is no placeholder left to follow), or its `page_token` was followed and came back empty;
    an unfollowed or expired token is unknown. Errors (a login error included), timeouts and a
    missing echo are "unknown", never "absent", and never stop the other results being read; an
    error response that echoes no conditions takes the run's country, language and device.
    SerpApi's `page_token` expires within a minute and must be used at once.
    Source: DataForSEO SERP API docs (`load_async_ai_overview`); SerpApi Google AI Overview API docs.
17. **Results vary.** Overviews differ by country, language, device and day. Every observation keeps
    those conditions; one older than 30 days is stale and is not used as confirmation. "No overview
    seen" means only that none appeared in that check.
18. **Citation matching is by normalised URL** (lowercase host, no scheme, no `www.`, no fragment, no
    tracking parameters, no trailing slash or `index.html`). A different URL on the same site is
    "your domain is cited on another page", not a citation of this page.
19. **Show rank beside a citation** ("cited, ranking 14" or "cited, not in the top 20 fetched"),
    as information only (see rule 6).

## Who lost clicks, and why

20. **Compare equal periods.** Two periods of the same length, outer-joined on query and page (a
    missing side counts as zero). Search Console keeps 16 months; an older start is incomplete.
21. **Rank first.** A drop of one position or more explains lost clicks before any AI Overview does.
22. **Demand second.** If impressions changed by more than 30%, the CTR comparison is unreliable
    (season, news, a trend). New and lost queries are excluded.
23. **The AI Overview pattern** is CTR falling while rank and impressions hold steady. Studies of
    pages with and without an overview find lower click rates on links when one is shown.
    Source: Pew Research Center, "Google users are less likely to click on links when an AI
    summary appears in the results", July 2025.
24. **Attribute carefully.** Only steady-rank, steady-demand click losses above a noise floor (at
    least 10 clicks and 10% of earlier clicks; rule of thumb) can point to an AI Overview, labelled
    per rule 14. Rank pages by those lost clicks. Never state "X% of your clicks" went to AI
    Overviews; the data cannot show it.
25. **Suggestions are tests.** Google promises no citation for any change. With the generative AI
    report: a page with AI impressions whose clicks fell gets "keep AI visibility, add a reason to
    click" (a template, data, a tool); a page with zero AI impressions but several High or observed
    queries gets "candidate: answer the question more directly".
