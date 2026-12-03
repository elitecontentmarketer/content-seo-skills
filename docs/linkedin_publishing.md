# Publishing to LinkedIn from a skill

LinkedIn skills in this pack draft and check posts with no connection at all. Scheduling and
publishing are optional. They go only through a scheduler that uses LinkedIn's official sign-in,
approved by the user on LinkedIn's own consent screen. Nothing here logs in as the user, drives
a browser on LinkedIn, or scrapes LinkedIn.

## Does self-hosted Postiz need your own LinkedIn developer app?

Yes. Postiz's self-hosting guide says to "create a new app" in LinkedIn's developer portal and put
the Client ID and Client Secret in `.env` (`LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`).
Postiz asks for the Share on LinkedIn, Sign In with LinkedIn (OpenID Connect) and Advertising API
products. The Advertising API part needs an application form and LinkedIn's approval, so a
self-hosted setup is not instant. LinkedIn also asks for a company page when you create the app.
Sources: docs.postiz.com/self-host/providers/linkedin,
learn.microsoft.com/linkedin/consumer/integrations/self-serve/share-on-linkedin (checked 2026-12-03).

## Lowest-setup routes, in order

1. **Postiz Cloud (about 10 minutes, paid after a 7-day trial).** The developer app is Postiz's,
   so you only click Connect and approve on LinkedIn. Then either:
   - add the official Postiz MCP server (`https://mcp.postiz.com/mcp-oauth-dynamic`, which signs
     you in with OAuth, so no key to copy), or
   - copy an API key from Settings → Developers into your local `.env` as `POSTIZ_API_KEY`.
2. **Self-hosted Postiz (no subscription, most setup).** Docker with Postgres and Redis, your own
   LinkedIn app with the products above, wait for the Advertising API approval, set the redirect
   URI `https://<your-domain>/integrations/social/linkedin`, then generate an API key in your own
   instance and set `POSTIZ_API_URL` to it.
3. **Mixpost Lite (MIT, self-hosted)** also needs your own LinkedIn app, so it is not less setup.

## What the agent does

- Lists the route it wants (for example "add the Postiz MCP server so I can schedule this post")
  and waits for a yes.
- Never signs in for you. You approve LinkedIn's consent screen yourself.
- Creates posts as `draft` by default. `schedule` or `now` only when you ask for that post.
- API call: `POST {POSTIZ_API_URL or https://api.postiz.com/public/v1}/posts` with header
  `Authorization: <key>`; list channels first with `GET /integrations`.

## Leave these off

- The Postiz browser extension reads logged-in session cookies for platforms without a posting
  API. Postiz itself warns it can break platform terms. Not used by this pack.
- Postiz "Plugs" (auto-repost, auto-comment). Not used by this pack.
