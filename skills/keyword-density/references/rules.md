# Keyword density rules

Numbered so scripts and the report can point to them. Each rule says what it means, how it is
checked, and where it comes from. "Practice" means common SEO practice, not something Google
documents. "Heuristic" means a number this skill chose; the report says so whenever it quotes one.

## Framing (rules 1 to 4)

1. **Google has no keyword density target.** No percentage is rewarded. Every report opens with
   this line, and density is shown only as a smoke alarm for repetition.
   Check: written into every output's `framing` field; there is no density band and no pass/fail.
   Source: Google's Matt Cutts, "What is the ideal keyword density of a page?" (Google Search
   Central YouTube channel, 2011): the first one or two mentions help, after that returns diminish
   and heavy repetition starts to look like stuffing. Google's SEO Starter Guide: "Excessively
   repeating the same words over and over (even in variations) is tiring for users"
   (developers.google.com/search/docs/fundamentals/seo-starter-guide). Google representatives have
   also said in public Q&A sessions that density is not something to focus on; that is not in
   Google's documentation, so the skill treats it as practice.

2. **Low density is never a problem on its own.** A page that mentions its topic twice in 1,500
   words can rank fine. Check: no finding is ever raised for low density.
   Source: as rule 1; Google's SEO Starter Guide lists keyword stuffing among things not to do and
   sets no minimum (developers.google.com/search/docs/fundamentals/seo-starter-guide).

3. **Pages can rank through meaning, not just matching words.** Google's systems understand
   synonyms and related wording, so a page can rank for a query it never states word for word.
   Check: a missing placement is a prompt for a human read, not an automatic error (agent step 2).
   Source: Google, "How Search works: ranking results" (google.com/search/howsearchworks), which
   describes keyword matching as a basic signal and language understanding beyond it.

4. **No claims from leaked or reverse-engineered ranking documents.** The 2024 leak of Google API
   documentation lists attribute names without weights or use; the skill never cites it, never
   names any "stuffing score", and never says density is measured a particular way by Google.
   Check: tests assert outputs contain no "penalty" and no leaked attribute names.

## Repetition (rules 5 to 9)

5. **Keyword stuffing is defined by Google's spam policy, with three examples:** lists of phone
   numbers without added value; blocks of text listing cities and regions a page is trying to rank
   for; repeating the same words or phrases so often that it sounds unnatural. The report may use
   the words "spam policy" only when a flagged block clearly matches one of these examples
   (`spam_policy_example: true`), and never says "penalty".
   Source: developers.google.com/search/docs/essentials/spam-policies#keyword-stuffing

6. **Density is a review trigger only:** grouped density above 2.0% on a page of 300 words or more
   asks for a read-through. Heuristic. Above 3.0% counts as a second signal and raises severity
   one step (heuristic; `--strong-density`). Short pages are left out because one or two mentions move
   the percentage a lot. Check: `stuff_density`. When 80% of the hits are written as a name
   ("Core Web Vitals"), the evidence carries `named_term` and the severity drops one step: a
   product or proper name repeated on its own page is rarely stuffing.

7. **Runs of repetition read unnaturally:** the exact phrase in 3 or more consecutive sentences or
   list items, or in more than half of the subheadings (H2 to H6) when there are at least 3.
   Heuristic, matching the spam policy's "sounds unnatural" example. Check: `stuff_run`, with the
   sentences and headings quoted as evidence. A run of 5 or more sentences that is not a name counts
   as the spam policy's unnatural-repetition example (heuristic; `--spam-run`); shorter runs are
   only worth a read-through. A run of a name (`named_term`) is never marked as a spam-policy
   example. On guessed targets the same checks also run on the most repeated two- or three-word
   phrase in the body and the one shared by the most subheadings (3 or more uses), recorded as `phrase_checked` with `phrase_source: most
   repeated`.

8. **Keyword lists:** a sentence or block with 8 or more comma, semicolon, pipe or spaced-slash
   separated items of 4 words or fewer, making up at least 80% of the run (so a long sentence with
   a few commas does not count; web addresses are ignored), including footer and hidden-element
   text. Heuristic, matching the spam policy's city-list example. Ordinary feature lists also trip
   it, so the agent reads each one. Check: `stuff_list`; `term_block` marks place-name or one-term
   lists. A footer or hidden list that is mostly links (`mostly_links`) is navigation or a tag
   list: it is shown, but never marked as a spam-policy example.

9. **A number never proves stuffing.** The agent reads every flagged sentence and decides "sounds
   unnatural" or "reads fine", and drops false alarms with a reason. It never invents a stuffing
   claim without a flagged sentence. Source: rule 5's wording is about how text reads.

## Placement (rules 10 to 14)

10. **Title.** Google: titles should be descriptive and concise, without keyword stuffing or
    repeated boilerplate (developers.google.com/search/docs/appearance/title-link). Practice: the
    main query usually belongs in it; Google does not say this. Check: `place_title`; whole-word
    match, else a natural variant, else 80% of the query's content words present (heuristic).
    Title length and title/H1 agreement are reported as context.

11. **Main heading (H1).** Practice: the H1 tells the reader what the page is about and usually
    carries the main query or a close variant. Missing or multiple H1s are noted, not scored.
    Google says heading order does not matter for Search (SEO Starter Guide). Check: `place_h1`.

12. **Opening.** Practice: the main query or a variant in the first 100 words of the main content
    confirms to a reader that they landed in the right place. Not a Google rule; the report says
    "practice". Check: `place_open`; a hit must sit fully inside the first 100 words.

13. **Meta description and URL slug** carry little weight; they are reported as low-priority
    context only. Source: developers.google.com/search/docs/appearance/snippet (descriptions are
    used for snippets); SEO Starter Guide: keywords in the domain name or URL path "alone have
    hardly any effect beyond appearing in breadcrumbs".

14. **Natural variants count.** A plural, a reordered phrase or a close variant is recorded as
    "natural variant used" and never asked to be changed to the exact phrase. Awkward or misspelled
    queries should not be copied into copy. Source: rule 3; title-link guidance against stuffing.

## Coverage and spread (rules 15 to 18)

15. **Use the words searchers use.** Other queries the page already earns impressions on (10 or
    more) whose content words the page mostly lacks (under 50% present) are listed as coverage
    gaps. The agent drops ones that belong to a different intent. Heuristic thresholds.
    Source: SEO Starter Guide ("anticipate" the words people search with).

16. **Where the query appears** (first, middle, last third of the body) is shown as information on
    pages of 600 words or more. It has no severity. Practice.

17. **Count whole words in main content only.** "seo" is not found in "Seoul"; navigation, header,
    footer, reader comments, code blocks, elements marked hidden, and text or subheadings repeated
    on more than 30% of crawled pages (when 5 or more pages) are left out.
    Hyphens split ("on-page" = "on page"). Overlapping hits count once. Words in any alphabet count;
    in Chinese and Japanese each character counts as one word. Accents are ignored when matching
    ("cafe" finds "café" as a variant) but not when counting exact hits. The common-word list and
    the plural/verb matching are English-only, so pages in other languages (`non_english_pages`)
    get approximate numbers and the report says so. Check: `count`.

18. **State the method.** Density = hits / all words (stop words included) x 100. Exact and grouped
    (exact + variants) are both shown. The common-word table leaves out stop words and says so.

## Targets and overlap (rules 19 to 24)

19. **The primary query comes from Search Console.** It is the page's highest-impression query over
    28 days or more (default 90), ties broken by clicks, then the shorter query. Branded queries are
    set aside; a multi-word brand name matches only as a whole, so "Acme Content" does not set
    aside every query with "content" in it. With no data the target is a "guessed target" from the
    H1 or title, and says so. A headline longer than four content words is narrowed to the 2-4 word
    phrase from it that the page repeats 3 or more times; for guessed targets the opening counts as
    on topic when it holds half the headline's words, since headlines are rarely repeated word for
    word. A top query under 10 impressions (`low_data`) is reported at severity 1 only, and a
    placement item on a guessed target drops one severity step (heuristic): a headline is a weak
    stand-in for a real query. Repetition on guessed pages is also checked on the most repeated
    phrase (rule 7).
    Search Console leaves out rare (anonymised) queries, so totals run low.
    Source: support.google.com/webmasters/answer/7576553 (Performance report);
    developers.google.com/webmaster-tools/v1/searchanalytics/query (rows, startRow paging).

20. **Missing from all three places (title, H1, opening) is the clearest sign of under-use.**
    Severity rises with the number of places missing: one place = 1, two = 2, three = 3, then one
    step lower on guessed targets and always 1 on `low_data` targets. Heuristic. Practice.

21. **Several pages aimed at the same query is not a punishment by itself.** Google ranks what it
    finds most useful. Google representatives have said in public Q&A sessions that this carries no
    penalty and is often fine when the pages serve different intents; that is not in Google's
    documentation, so the skill treats it as practice. The nearest documented point: duplicate
    content "is not a violation of our spam policies" (SEO Starter Guide). The skill groups pages
    only when their primary queries share the same content words (any order) and come from real
    data, and the agent reads both pages before suggesting merge, differentiate or "leave alone".
    Severity (heuristic): 3 when two pages' bodies share 70% or more of their five-word sequences,
    2 when their titles or H1s share 80% or more of their content words, otherwise 1.

22. **Near-identical titles or H1s** (80% of content words shared after removing the site name) are
    shown as a sign two pages may compete. Heuristic. Title pairs not already in a same-query group
    become severity 1 items (`similar_titles`). Source: title-link guidance on distinct titles.

23. **Near-identical body text** (70% of five-word sequences shared) on pages already linked by
    query or title suggests merging and pointing one URL to the other. Heuristic.
    Source: developers.google.com/search/docs/crawling-indexing/consolidate-duplicate-urls

24. **Templated pages** that differ only by a name (a city, a product) in groups of 3 or more are
    flagged as a group. The agent judges whether each page serves a real local or product need.
    Heuristic thresholds: pages count as one template when 90% of their five-word sequences match
    after the page's own name words are masked; at most 80 pages per candidate group are compared;
    a group of 5 or more is severity 3, smaller groups severity 2. Source: spam policies, doorway abuse
    (developers.google.com/search/docs/essentials/spam-policies#doorways).

## Ranking (rule 25)

25. **Fix order.** Severity 3 first, then 2, then 1. Within a tier: repetition worth a read-through,
    then main query missing from key places, then overlapping pages, then coverage gaps; then by
    page impressions. Repetition severity is 1 plus the number of signals (density, run, list,
    density above 3.0%), capped at 3. Coverage gaps are severity 2 when a missing query has 100 or
    more impressions or there are 3 or more gaps, otherwise 1. These numbers are heuristics. Wording stays calm: "worth a read-through", never "penalty". The phrase
    "spam policy" appears only under rule 5's condition.
