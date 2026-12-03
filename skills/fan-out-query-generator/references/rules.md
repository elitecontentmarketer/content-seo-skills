# Rules for fan-out coverage checks

Numbered so scripts, SKILL.md and reports can point at them. "Skill default" marks a threshold this
pack chose; it is not a Google figure and the report says so. Sources are listed at the end.

## Generating sub-queries

1. **A sample, not Google's list.** Generated sub-queries model what an AI search system might ask
   next. They have no search volume and are not keywords. Use them to find gaps in what a page
   answers. A natural question heading is fine; never paste the sub-query list onto the page or
   copy a generated string word for word. Google calls
   writing "just for generative AI search" unnecessary and says its systems match meaning, not exact
   wording. [G-AI]
2. **One type per sub-query, from seven.** reformulation, implicit need, comparison, recency,
   contextual variation, next step, disambiguation. These seven types are this skill's own working
   list for drafting follow-ups; Google defines query fan-out but does not publish fan-out types.
   A type that does not fit this query is skipped with a reason. The list is never padded to reach
   a count.
3. **Types follow intent.** Intent is labelled first (informational, commercial, transactional,
   navigational, or mixed for the agent to settle). Comparison and pricing sub-queries only for
   commercial or transactional queries, or when the page already earns "vs", "alternative" or price
   queries in Search Console. Recency only when the query depends on freshness (rule 5).
4. **The user's own queries come first.** Related queries from the user's Search Console data are
   added and labelled "from Search Console"; everything else is labelled "generated". In a
   duplicate pair the real query wins.
5. **Years only where freshness matters, and only the current one.** A year appears only on
   queries that depend on freshness (best/top/price/stats/latest/version, "what's new" or "new
   features", this year or last year in the query, or commercial and transactional intent), and it
   is always the run year taken from the system clock. Old years are rewritten; years on other
   queries are removed. A year that names a product version (Excel 2016, Windows 2000) is left
   alone: the script never changes a year that is in the parent query, and the agent puts back any
   other version year it rewrote.
6. **No near-duplicates; 8 to 12 per target.** Two sub-queries whose word sets overlap 80% or more
   (Jaccard), or that share the same content words, are one sub-query, unless one adds a real
   qualifier ("free", "for students", "ipad"); words like "best" or "top" are not qualifiers. A
   Search Console query that only rewords the target ("deal", "discount", "on sale", a typo) is
   the same search, not a follow-up, and is listed under `gsc_rewordings` instead; "sales" on its
   own is a topic ("sales enablement"), not a deal word. The 8-12 range is a skill default; over
   the cap, real queries stay and the rest are kept round-robin across types.
7. **Fan-out varies and cannot be observed.** AI search systems choose follow-up questions per
   person and per session. Nobody outside Google can see them, and two runs of one search can
   differ. Every report says this.

## Mapping queries to pages

8. **Each query belongs to the page that earns it.** With query+page data, the page with the most
   impressions (then clicks) owns the query. When a second page has at least 25% of the top page's
   impressions and at least 20 of its own (skill defaults), the two are competing and the user picks
   one owner before adding anything. Without page data, mapping falls back to shared words in the
   title and headings, is labelled "mapped by text match, not by Search Console", and no
   competing-pages claim is made. Google advises reducing duplicate content. [G-AI] [G-canon]

## Checking pages

9. **Raw HTML only; JavaScript pages are "cannot judge".** The skill reads the HTML the server
   sends. A page counts as JavaScript-only when its main text is under 150 words (skill default)
   and either it has an app mount point (`root`, `app`, `__next`) and fewer than 300 visible words
   in the whole raw HTML, menus included, or it loads three or more scripts and has fewer than 200
   visible words in the raw HTML (skill defaults). A short page with plenty of HTML text is thin,
   not JavaScript. Google can render JavaScript, so this is a limit of the skill, not a verdict:
   those pages are reported "cannot judge" and the user pastes the text. They are never scored
   missing. [G-AI] [G-js]
10. **Eligibility first.** To appear in Google's AI features a page must be indexed and eligible
    for a snippet. A page fails when it is not a 200 response, has `noindex` (meta robots,
    meta googlebot or `X-Robots-Tag`), has `nosnippet` or `max-snippet:0`, or names another URL as
    its canonical. Google also requires the site to be included in generative AI features in Search
    Console; scripts cannot see that setting, so the agent asks the user to confirm. Ineligible pages
    are still scored, with the blocker shown first. [G-AI] [G-robots] [G-canon]
11. **Evidence is found section by section.** Pages are split at H1-H4; text before the first
    heading is "Intro". This is how the skill locates a passage, not advice to split pages: Google
    says there is no need to break content into small pieces. [G-AI]

## Judging coverage

12. **Scripts propose, the agent decides.** Word-share scores give "answered?", "partial?" or
    "missing?" (0.6 and 0.3 cut-offs, skill defaults). The score is a weighted share, not a plain
    one: words the sub-query shares with its parent query count 0.25, a word found only in the
    heading counts 0.5, a distinctive word in both heading and passage adds a 0.15 bonus, and long
    sections are scored in passages of about 220 words (all skill defaults). The agent reads every
    quoted passage and sets the final status.
13. **Shape matters, not word overlap.** These shape checks are skill heuristics: a comparison
    needs two capitalised names and a contrast word; a pricing answer needs an amount or a clear
    "not public / contact sales"; a how-to needs a numbered list or three steps; a definition says
    what the thing is in its first sentence. A passage under 40 words (skill default) cannot count
    as answered. Failing a check caps the candidate at partial. A page stuffed with the right words
    never passes on overlap alone. [G-spam]
14. **No quote, no credit.** Every answered or partial cell carries a quoted excerpt of up to 40
    words with its page and heading. The report checks it: the excerpt must be copied from that
    page's text (pasted-text pages included), ignoring case, spacing and a trailing "...", and be at
    most 40 words. A cell with no excerpt, a paraphrased or invented one, or one over 40 words is
    counted as missing and listed as demoted with the reason.
15. **Coverage matrix.** Rows are sub-queries, columns are pages. Page coverage = (answered + half
    of partial) / scored cells; "cannot judge" cells are left out.

## Fixing gaps

16. **Sections on existing pages first.** Every gap starts as "add a section to <page>". This step
    alone never proposes a new URL.
17. **A new page needs a cluster with demand.** Only when three or more related missing
    sub-queries (same head term and type) also have at least 50 Search Console impressions for
    matching queries landing on other pages (skill defaults). Without Search Console data, no new
    page is proposed and the report says why. Making a page for every variation, including fan-out
    queries, to manipulate rankings is scaled content abuse. [G-AI] [G-spam]
18. **Name what only the user can add.** Each fix gets a heading, a one-line answer and the
    first-hand material only the user has (a test, a screenshot, their own numbers). When there is
    nothing original to add, the fix says "skip this one". Google rewards a unique point of view and
    non-commodity content over restating what is already out there. [G-AI] [G-helpful]
19. **Write for the reader.** Lead with the plain answer, then the proof. Organise with headings
    that help people navigate. No special phrasing for AI systems. [G-AI] [G-helpful]
20. **Freshness is about facts, not dates.** For freshness-dependent queries, a page whose newest
    year is in the past is flagged. The year comes from the title, H1 and `dateModified`; the
    opening text is used only when those have none, and years after the run year are ignored, so a
    forecast ("by 2030") does not hide an old title. Change the year when
    the facts change, never to look fresh. [G-helpful] [G-AI]
21. **Measure in Search Console; promise nothing.** Compare the page's Performance data before and
    after the edit. Google counts AI Overviews and AI Mode there, and where Search Console shows
    generative AI reporting for the site it can be read on its own. Indexing and serving are never
    guaranteed, so no report promises a citation or link. [G-AI]
22. **Re-check every 90 days** (skill default). The report gives the date.
23. **Thin and over-split pages are flags to read.** A mapped page under 300 words (skill
    default), or two pages whose H2-H4 headings overlap 70% or more (skill default), go in "check
    before you edit". Google says there is
    no ideal page length, so the agent reads both pages before suggesting a merge or expansion.
    [G-AI]

## Forbidden advice (F1-F8)

- **F1.** No structured data or schema markup presented as needed for AI features. Google says
  none is required. [G-AI]
- **F2.** No llms.txt or other AI text files, Markdown copies, or "chunking" advice. Google Search
  ignores those files and does not need content cut into pieces. [G-AI]
- **F3.** No claim that a fix guarantees an AI Overview, AI Mode mention or citation. [G-AI]
- **F4.** No presenting generated sub-queries as real searches, or attaching volumes to them.
- **F5.** No exact-phrase insertion, keyword stuffing, or hunting every long-tail variation.
  [G-AI] [G-spam]
- **F6.** No new URL per sub-query and no near-identical pages for variations. [G-spam]
- **F7.** Never invent first-hand material, test results, quotes or prices. Suggest only what the
  user can supply.
- **F8.** No keyword-volume provider. Priority comes from the user's own Search Console
  impressions; paid tools are not needed.

## Sources

Read 2026-12-03.

- [G-AI] Google Search Central, "Optimizing your website for generative AI features on Google
  Search" (page last updated 2026-12-02):
  https://developers.google.com/search/docs/fundamentals/ai-optimization-guide (the older
  /search/docs/appearance/ai-features address redirects there)
- [G-helpful] Google Search Central, "Creating helpful, reliable, people-first content":
  https://developers.google.com/search/docs/fundamentals/creating-helpful-content
- [G-spam] Google Search Central, "Spam policies for Google web search" (scaled content abuse,
  keyword stuffing): https://developers.google.com/search/docs/essentials/spam-policies
- [G-robots] Google Search Central, "Robots meta tag, data-nosnippet, and X-Robots-Tag
  specifications": https://developers.google.com/search/docs/crawling-indexing/robots-meta-tag
- [G-canon] Google Search Central, "How to specify a canonical URL":
  https://developers.google.com/search/docs/crawling-indexing/consolidate-duplicate-urls
- [G-js] Google Search Central, "Understand the JavaScript SEO basics":
  https://developers.google.com/search/docs/crawling-indexing/javascript/javascript-seo-basics
