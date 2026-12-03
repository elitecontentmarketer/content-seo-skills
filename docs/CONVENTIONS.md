# Conventions for building a skill in this pack

Read this before adding or changing a skill. `tools/validate.py` enforces the parts a script can check.

## The angle

Other SEO skill packs exist. Ours is different in three ways, and every skill must show all three:

1. **Free data only.** Google Search Console, PageSpeed Insights (needs the user's own key; keyless quota is shared and usually spent),
   pages fetched directly, the user's own exports, and open-source MCP servers with free tiers.
   No Ahrefs, Semrush, Moz, SE Ranking or other paid dependency. An optional paid source may be
   mentioned only as "if you already have it", never required.
2. **Bulk and connected.** The web tool does one item. The skill does a whole site, a whole
   Search Console export, or a list of hundreds of items, and ranks what to fix first.
3. **Plain-language output.** Results read like a note from a colleague: what is wrong, why it
   matters, what to change, in that order. Define any SEO term in one clause the first time it
   appears in a report. No jargon walls. Lead with the top 5 fixes, then the full table.

## Layout

```
skills/<slug>/
  SKILL.md              # frontmatter + steps; under 300 lines
  references/rules.md   # the research rules as a numbered, checkable list, with sources
  scripts/              # Python 3.9+ standard library only
    seokit/             # copied from shared/seokit by tools/sync_shared.py; never edit here
    <task>.py
  tests/
    fixtures/           # sample HTML, CSV, JSON; no live network in tests
    test_<task>.py      # unittest; run with python3 -m unittest discover skills/<slug>/tests
```

## SKILL.md rules

- `name`: equals the folder name; lowercase letters, digits, hyphens; max 64 chars; must not
  contain "claude" or "anthropic".
- `description`: max 1,024 chars, third person, says what it does AND when to use it, with the
  phrases a user would actually type. Mention bulk/site-wide.
- `license: MIT`.
- Body sections, in this order:
  1. One-paragraph purpose.
  2. **Safety** — paste the block from `docs/safety_block.md` verbatim.
  3. **Modes** — Reduced (no connections) and Connected (what it connects, why). Reduced is
     described first and must fully work.
  4. **Steps** — numbered. Tell the agent exactly which script to run with which arguments,
     and what to do with the output.
  5. **Rules** — point to `references/rules.md`; the agent applies them when judging.
  6. **Report format** — the plain-language shape, with a short example.
- Explain why instead of shouting MUST/NEVER. Forward slashes in paths. One example input and output.

## Script rules

- Standard library only, so nothing needs installing. `python3 scripts/x.py --help` must work.
- Handle errors in the script: bad URL, timeout, 403, non-HTML, empty CSV, wrong columns. Print a
  one-line plain explanation to stderr and exit non-zero; never a raw traceback for expected
  failures.
- Read inputs from arguments or files. Write machine output as JSON or CSV to `--out` (default
  stdout) so the agent can summarise it. Keep wording for humans in SKILL.md's report format.
- Import shared code as `from seokit import ...` with the script's own folder on `sys.path`.
- Network: only `seokit.fetch` (robots-aware, rate-limited, clear user agent). No other hosts
  except Google APIs the user approved.
- Never read or print environment secrets except the specific key variable named in SKILL.md.

## Search Console data

Scripts never handle Google sign-in. They accept a CSV with columns
`query,page,clicks,impressions,ctr,position` (any subset that the task needs; header names are
matched case-insensitively, and the Search Console UI export names "Top queries"/"Top pages" are
accepted). The user gets that CSV either by exporting from the Search Console UI (reduced mode) or
by approving an open-source Search Console MCP server that they sign in to themselves, after which
the agent saves the rows to CSV with `seokit.gsc.write_rows`.

## Tests

- Fixture-based, offline, fast. Cover the happy path and at least three failure inputs.
- `python3 tools/validate.py` must pass before a skill is done.
