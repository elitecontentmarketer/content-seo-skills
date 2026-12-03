# Headline rules: page titles and H1s

Numbered, checkable rules. `score_headlines.py` maps each one to a check id (`R01` = rule 1) or marks
it as judgment-only or unsupported. A number in a rule that comes from this pack rather than a
source is labelled **(our heuristic)**. Status tags: **GUIDANCE** (Google says so), **STUDY** (an
observational study, correlation only), **HEURISTIC** (our cut-off, adjust freely),
**UNSUPPORTED / FOLKLORE** (no good evidence; never scored).

Sources used below:

- [G-TL] Google Search Central, "Influencing title links in Google Search" (developers.google.com/search/docs/appearance/title-link).
- [G-HC] Google Search Central, "Creating helpful, reliable, people-first content" (developers.google.com/search/docs/fundamentals/creating-helpful-content).
- [G-SSG] Google Search Central, "SEO Starter Guide" (developers.google.com/search/docs/fundamentals/seo-starter-guide).
- [AH21] Ahrefs, "Google rewrites 33.4% of titles" study, 2021 (ahrefs.com/blog/title-tags-study).
- [ZY22] Zyppy (Cyrus Shepard), "Google title rewrite study", 80,959 titles on 2,370 sites, 2022 (zyppy.com/seo/google-title-rewrite-study/).
- [BL19] Backlinko, "Google organic CTR stats" (4 million Google search results; published 2019, updated 2025) (backlinko.com/google-ctr-stats).
- [GSC] Search Console Help, "Performance report (Search results)".

## Page-level rules

1. **Every indexable page has a title.** A non-empty `<title>` element on every page you want in
   search. Pages marked `noindex`, or whose canonical points elsewhere, are exempt from this and
   every other rule: their titles do not show in search, so they are listed as left out. GUIDANCE [G-TL].
2. **The title describes the page.** Not a bare label such as "Home", "Profile", "Untitled" or just
   the domain. GUIDANCE [G-TL]. Script half: generic-label list. Judgment half: is it genuinely
   descriptive?
3. **Each title is unique across the site.** Duplicate or near-identical titles (paginated
   archives, templated location pages) make pages hard to tell apart; Google calls these out.
   GUIDANCE [G-TL]. Near-duplicate cut-off: word-set similarity of 0.9 or more (our heuristic).
4. **One non-empty H1 per page.** Google says several H1s do not harm ranking, so this is a
   clarity and accessibility rule: one clear main heading tells readers and Google which line is
   the page's title, and Google uses the main visible heading as a source when it writes its own
   title link. GUIDANCE (indirect) [G-TL]. Fail: no H1 or an empty H1. Warn: more than one.
5. **Title and H1 agree.** When the title does not match the page's main visible heading, Google
   is more likely to show different text. GUIDANCE [G-TL]. Agreement cut-off: overlap of 0.6 on
   content words (our heuristic).
6. **Keep titles to about 60 characters / 600 pixels.** Google truncates by pixel width (no fixed
   limit in its docs); [ZY22]: "Google typically limits titles to 600 pixels", roughly 600 px of
   20px Arial on desktop. [ZY22] rewrite rates by length: over 60 characters, 76%+ rewritten; over
   70, 99.9%; 51-60, 39-42% (the lowest). STUDY. Cut-offs: pass up to 60
   characters and 600 px, warn to 70 characters / 700 px, fail beyond (700 px is our heuristic).
7. **Avoid very short titles.** Very short titles were rewritten at high rates in [ZY22]; Google
   tends to add context. STUDY. Warn under 20 characters (our heuristic).
8. **No keyword stuffing.** Repeating the same words, or listing variants ("Cheap shoes, shoes
   sale, buy shoes"), is named by Google as a reason it rewrites titles. GUIDANCE [G-TL]. Fail at
   one word used 3+ times or a phrase repeated 3+ times; warn at a phrase used twice (our heuristic).
9. **No half-empty or boilerplate titles.** A title that is only a separator plus site name
   ("| Site Name"), or a long shared template with a thin unique part, is listed by Google as a
   rewrite trigger. GUIDANCE [G-TL]. Fail: nothing but the brand and separators. Warn: a title that
   starts or ends with a separator, or has one word besides the brand ("Pricing | Acme", our
   heuristic; skipped when rule 2 already flags a generic label). Set-level warn: 30+ pages sharing
   first or last 4 words with fewer than 3 unique content words left (our heuristic).
10. **Brand once, at the start or end.** Google suggests a site name delimited from the rest of
    the title, and lists repeated site names as a problem. GUIDANCE [G-TL]. Warn when the brand is
    over 40% of the title, so it outweighs the description (our heuristic); the home page is exempt,
    since it leads with the brand by design.
11. **No obsolete titles.** Google's own example: a title naming an old year on a page that has
    been updated. GUIDANCE [G-TL]. Script: fail when the page carries a dated update ("Updated
    March 2026", "Last reviewed 2026") newer than the year in the title; the words "latest" or
    "current" alone do not count. Warn when the H1 or the top of the page shows the current year
    but the title names an older one, and when the title has a year the H1 lacks.
12. **The title is accurate.** Google rewrites titles that do not reflect the page; its helpful
    content questions ask whether the heading "provides a descriptive, helpful summary" and
    "avoids exaggerating". GUIDANCE [G-TL] [G-HC]. Script half: an item count in the title ("11
    tools", "10 Best Podcast Hosting Platforms") compared with the page's list items or H2 count
    (warn above 20% apart, our heuristic). Time spans ("in 30 days") are not item counts.
    Judgment half: does the page deliver the promise?
13. **Title in the same language and script as the page.** Google may pick a different title when
    the title's language or script differs from the content. GUIDANCE [G-TL].

## Search Console rules (need query+page rows)

14. **The title contains the page's top query.** The query with the most impressions (times the
    page appeared in search), skipping branded queries. Searchers scan for their words, and Google
    advises using the words people search for. GUIDANCE [G-SSG]. Pass: exact phrase. Warn: all
    words out of order, or 50-99% of the words (our heuristic). Fail: under 50%. Only pages with
    100+ impressions in the window are judged (our heuristic noise floor).
15. **The H1 contains the page's top query.** Same test on the first H1. GUIDANCE [G-SSG].
16. **Big queries are not ignored.** A non-branded query in the page's top 5 by impressions, or
    with 20%+ of its impressions, and at least 10 impressions (our heuristic), that shares no word
    with the title or H1 is listed. Judgment half: does the page answer it, or does it belong on
    another page? [GSC].
17. **Front-load the primary keyword.** Put the primary keyword (the user's target keyword, else
    the top query) in the first 35 characters, so it survives truncation on narrow screens.
    HEURISTIC (35 is ours; common practitioner advice).
18. **Avoid brackets, and never hide the keyword in them.** [ZY22]: Google rewrote 77.6% of titles
    with square brackets and removed the bracketed text 32.9% of the time; 61.9% for parentheses.
    STUDY. Warn on any bracket; fail when the keyword sits only inside one. Empty pairs and a
    bracket glued to a word ("CSS random() Function") are code, not brackets, and are skipped.
19. **One separator, preferably a dash.** [ZY22]: Google removed or replaced pipes 41.0% of the
    time, dashes 19.7%. STUDY. Info only; never ranks a page on its own.
20. **Numbers must be backed by the page.** A number in the title should match the H1 and the
    page. No credit for simply having a number: evidence for a number lift in click rate is mixed.
    Script: digits in the title missing from the H1 (warn); digits found nowhere on the page (info).
21. **The title's promise matches the page type.** A "best X" or "N tools" title on a page that is
    a single product page, or a "how to" title on a comparison, sets the wrong expectation.
    GUIDANCE [G-HC]. Script half: a structural page-type guess (info). Judgment half: confirm it.
22. **Measure how often Google rewrites your titles.** Benchmarks: 33.4% of titles rewritten
    [AH21], 61.6% [ZY22]. Google's URL Inspection API reports index and canonical status, not the
    title shown in results, and scraping Google results is out of bounds for this pack, so the
    shown title comes from a CSV the user fills in by hand.
23. **Fix the pages with the most impressions first.** Rank by impressions, then number of failed
    rules, then position. Pages already on page one (average position 1-10) gain visits fastest
    from a better title: [BL19] measured an average 27.6% click rate for the first organic result,
    falling sharply down the page. Context only: no click-rate promise is made. [BL19] [GSC].

## Unsupported or folklore (never scored)

24. **"Power words" raise clicks.** UNSUPPORTED. Word lists in popular headline analyzers are not
    backed by published, independent tests. The skill keeps no such list.
25. **An "emotional marketing value" score predicts performance.** FOLKLORE. The method behind the
    commonly quoted EMV score is not published or validated.
26. **There is one ideal headline word count (6 words, 8 words...).** UNSUPPORTED. The quoted
    figures come from unpublished data; length is covered by rule 6 in pixels instead.
27. **Raising click rate raises rankings.** UNSUPPORTED as a simple lever. Google staff have said
    click rate is not used as a direct ranking factor; 2023 antitrust testimony showed click data
    feeds some Google systems, but not as a title-to-rank dial. The skill promises more visits from
    the same position, not a better position.
