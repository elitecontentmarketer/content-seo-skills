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

## How these skills behave

- Nothing is installed or connected without asking you first. See [SAFETY.md](SAFETY.md).
- Every skill has a reduced mode that needs no connections: paste text, give a URL, or drop in a CSV.
- Scripts are plain Python 3.9+ with no packages to install.
- The built-in crawler respects `robots.txt` and stops at 500 pages unless you raise the cap.

## Contributing

See [docs/CONVENTIONS.md](docs/CONVENTIONS.md). Run `python3 tools/validate.py` before opening a pull request.

## Licence

MIT. Each skill matches a free web tool at https://www.elitecontentmarketer.com/tools/.
