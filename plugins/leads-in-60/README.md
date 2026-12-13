# Leads in 60 (Claude plugin)

Paste your website. Claude finds 25 companies that need what you sell right now, the right person at
each one, a checked work email, and writes a first line, an email, a LinkedIn DM and a follow-up for
every lead. You get the list in the chat and as a CSV file you can import into any outreach tool.

## What you need

1. **Claude** (the desktop app, claude.ai, or Claude Code) on a plan that supports plugins.
2. **A Treg account** at https://treg.to. Treg pays for every data source this plugin uses: company
   search, news, job posts, people search, and email finding and checking. New accounts get $1 of free
   credit. A run costs about $0.40–$0.80.

You do not need an OpenRouter key or any other AI key: Claude does the thinking and writing.

## Install

**Claude app (desktop or claude.ai):** open **Customize → Plugins → Add marketplace**, enter
`riddhimaaan/leads-in-60`, then install **leads-in-60**.

**Claude Code:** paste this into your terminal:

```
claude plugin install leads-in-60 --marketplace riddhimaaan/leads-in-60
```

## Connect Treg (once)

The plugin adds Treg as a connector. Sign in once:

- **Claude app:** Settings → Connectors → **treg** → Connect, then sign in to Treg.
- **Claude Code:** run `/mcp`, pick **treg**, choose **Authenticate**, then sign in to Treg.

## Use it

Ask Claude:

> Find me 25 leads for https://yourcompany.com

or describe your offer:

> Find leads. We build outbound email systems for B2B SaaS companies with 10–200 staff in the US.

Optional extras you can add to the request: the job titles you want to reach, a country, and companies
to skip. A run takes about 5–10 minutes.

## What you get

- 25 leads, with companies that show a fresh buying signal first (raised money, hiring for a related
  role, launching, new leader) and companies that simply fit after them.
- For each lead: why now (with a link to the news or job post), the contact's name and title, their
  email and whether it passed a check today, their LinkedIn, and the four pieces of copy.
- A CSV file with all of it.

## Components

| Component | What it does |
|---|---|
| Skill `find-leads` | The step-by-step method: read the site, find companies, pick people, check emails, write copy |
| Connector `treg` | Treg's hosted connector (`https://treg.to/mcp`), used for every data lookup |
