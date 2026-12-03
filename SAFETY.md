# Safety rules

Every skill in this pack follows these rules. Each SKILL.md repeats the short version so an agent
sees it even when only one skill is installed.

## 1. Ask before installing or connecting anything

Before the agent installs a package, adds an MCP server, or connects to any outside service, it
lists:

- what it wants to install or connect,
- why this run needs it,
- what data will be sent there.

Then it stops and waits for a clear yes. A yes covers that one item for that one run. A new
item, or the same item in a later run, needs a new yes.

## 2. Sign-ups: the agent prepares, you finish

When a skill needs a free account or API key, the agent may do everything up to the last step:

- it opens the sign-up page,
- after you say yes, it fills in your email address,
- you complete the confirmation email, the Google sign-in, or any terms-of-service checkbox
  yourself,
- then the agent collects the key from the page you land on and stores it in your local `.env`.

The agent never types, asks for, or stores a password, and never accepts terms on your behalf.

## 3. Your data goes only where you said

The agent never sends your email address (beyond the sign-up form you approved), your site's data, or your files anywhere except the one
service you just approved. Pages are fetched straight from the site being checked. Nothing is
sent to Elite Content Marketer or to the pack's authors.

## 4. Keys stay on your machine

API keys go in a local `.env` file that is listed in `.gitignore`. Scripts read them from the
environment. They are never written into reports, logs, or committed files, and never copied into
other files.

Some services hand you a credential file instead of a key (a Google OAuth client or service-account
JSON). Keep that file outside any git repository (for example in `~/.config/<service>/`) and put
only its path in `.env`. Sign-in tokens that a tool saves in its own config folder stay there.

## 5. Every skill works with no connections

Each skill has a reduced mode that needs nothing installed and nothing connected: you paste text,
give a URL to fetch, or drop in a CSV you exported yourself. Connections only add scale.

## 6. Be polite to websites

The built-in crawler reads `robots.txt` and skips what it blocks, sends a clear user agent, waits
between requests, and stops at 500 pages unless you raise the cap. Only crawl sites you own or
have permission to check.

## 7. LinkedIn

LinkedIn skills draft and check posts. Publishing or scheduling goes only through a scheduler that
uses LinkedIn's official sign-in, which you approve yourself (for example Postiz). Nothing in this
pack logs in as you, drives your browser on LinkedIn, or scrapes LinkedIn.
