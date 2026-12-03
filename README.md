# content-seo-skills

Agent skills for SEO and content work. Each one runs on data you already have (Google Search
Console, PageSpeed Insights, your own pages), checks a whole site or a whole export at once, and
explains what to fix in plain language.

Works with Claude Code and any agent that reads `SKILL.md` (the Agent Skills open format).

## Install

All skills, in Claude Code:

```
/plugin marketplace add elitecontentmarketer/content-seo-skills
/plugin install content-seo-skills@content-seo-skills
```

One skill, in any agent that supports Agent Skills:

```
npx skills add elitecontentmarketer/content-seo-skills --skill <skill-name>
```

## Skills

| Skill | What it does across a site | Install one |
|---|---|---|
| [ai-overview-checker](skills/ai-overview-checker/SKILL.md) | Scores every Search Console query for AI Overview likelihood, checks which of your pages get cited, ranks pages that lost clicks. | `npx skills add elitecontentmarketer/content-seo-skills --skill ai-overview-checker` |
| [headline-analyzer](skills/headline-analyzer/SKILL.md) | Checks every title and H1 on your site against sourced rules and lists pages missing their top Search Console queries. | `npx skills add elitecontentmarketer/content-seo-skills --skill headline-analyzer` |
| [topical-map-generator](skills/topical-map-generator/SKILL.md) | Clusters your Search Console queries into topics, maps pages to them, ranks gaps, orphans and overlaps, and drafts hub links. | `npx skills add elitecontentmarketer/content-seo-skills --skill topical-map-generator` |
| [fan-out-query-generator](skills/fan-out-query-generator/SKILL.md) | Turns your top Search Console queries into likely AI sub-queries, checks each page for answers, ranks the sections to add. | `npx skills add elitecontentmarketer/content-seo-skills --skill fan-out-query-generator` |
| [keyword-density](skills/keyword-density/SKILL.md) | Crawls your site, pairs each page with its top Search Console query, and ranks stuffing, missing-query and overlap fixes. | `npx skills add elitecontentmarketer/content-seo-skills --skill keyword-density` |
| [geo-checker](skills/geo-checker/SKILL.md) | Crawls up to 500 pages and scores each for AI-search citation readiness, from bot access in robots.txt to answer-ready passages. | `npx skills add elitecontentmarketer/content-seo-skills --skill geo-checker` |

## How these skills behave

- Nothing is installed or connected without asking you first. See [SAFETY.md](SAFETY.md).
- Every skill has a reduced mode that needs no connections: paste text, give a URL, or drop in a CSV.
- Scripts are plain Python 3.9+ with no packages to install.
- The built-in crawler respects `robots.txt` and stops at 500 pages unless you raise the cap.

## Contributing

See [docs/CONVENTIONS.md](docs/CONVENTIONS.md). Run `python3 tools/validate.py` before opening a pull request.

## Licence

MIT. Each skill matches a web tool at https://www.elitecontentmarketer.com/tools/.
