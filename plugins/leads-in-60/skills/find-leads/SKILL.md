---
name: find-leads
description: >
  This skill should be used when the user asks to "find leads", "find me buyers", "find 25 leads",
  "get leads for my website", "find companies that need what I sell", "build a prospect list",
  "who should I sell to", or pastes their website or offer and wants B2B leads with contacts,
  emails and outreach copy.
metadata:
  version: "0.1.0"
---

# Find leads

Turn the user's website and/or offer into 25 B2B leads: companies that need what they sell **now**,
the right person at each, a checked work email, and ready-to-send copy (first line, email, LinkedIn DM,
follow-up). Show the leads in the chat and save them as a CSV file.

All outside data comes through the **Treg** tools: `balance`, `call`, `call_result`, `catalog_get`.
Do every piece of thinking and writing yourself: reading the site, choosing companies, judging fit,
picking people, writing copy. Never invent a company, event, person or email. Everything in the final
list must come from a tool result.

Exact request bodies, field lists and known quirks for every Treg call are in
`references/treg-calls.md`. Read it before Step 2. Copy rules are in `references/writing-copy.md`.

The user is usually not technical. Talk in plain words. Never show JSON, endpoint names or call ids.
Keep progress updates to one short line per step.

## Working rules

- **Parallel calls.** Send independent Treg calls together in one turn (up to 10 at once).
- **Spend caps.** Pass `max_cost_usd` on every `call`, with the value given in `references/treg-calls.md`.
- **Big answers.** Prospeo and job searches return 100–250 KB. Never read such an answer whole. Take its
  `call_id` (the first field of the answer, also visible when the answer is cut off or saved to a file)
  and read only the fields you need with `call_result(call_id, fields=[...], max_items=...)`. Reading
  with `call_result` is free. The field paths are listed in `references/treg-calls.md`.
- **Fatal errors.** If Treg says the token is rejected, the balance is too low, or the team is refused,
  stop, tell the user in one sentence, and point them to https://treg.to/app to top up or reconnect.
- **Normal misses.** A Prospeo `400` with `NO_RESULTS` is free and normal. An empty email or people answer
  is a miss, not an error. Move on.

## Step 0: Check setup and inputs

1. If no Treg tools are available, explain how to connect Treg (see "Connecting Treg" below) and stop.
2. Call `balance`. If `balance_usd` is under 0.50, say a run needs about $0.50–$1 of Treg credit and
   stop. If it is under 1.50, mention it and continue.
3. Inputs: a website, a description of the offer and who it is for, or both. If neither was given, ask
   one question for them and wait. Also use, when the user gives them: titles to reach, a country,
   companies to skip. Do not ask for these.
4. Tell the user in one line what happens next: about 5–10 minutes, roughly $0.40–$0.80 of Treg credit,
   25 leads plus a CSV file.

## Step 1: Understand the offer

1. Read the home page plus up to 2 key pages (pricing, about, product, customers) with whatever web
   fetch tool is available. If the site cannot be read and there is no offer text, ask the user for a
   two-sentence description of what they sell and to whom, and wait.
2. Write the buyer profile for yourself:
   - `offer`: one plain sentence, what they sell. `pain`: one sentence. `buyer`: one sentence on the
     buying company.
   - `industries`: 2–4 standard LinkedIn industry names (for example "Software Development",
     "Marketing Services", "Advertising Services"). Only use names that LinkedIn really uses.
   - `headcount_min`, `headcount_max`, `countries` (full English names; the user's country wins).
   - `target_titles`: 8–12 titles of the person who buys this, most likely first, including common
     spellings ("VP Sales", "VP of Sales", "Head of Sales"). The user's titles go first.
   - `fallback_titles`: 3–5 titles that could approve it (founder or CEO at small companies, CMO...).
   - `triggers`: 3–5 dated events that make a company need this now (funding, hiring for a role this
     supports, launch, new leader, expansion).
   - `news_queries`: 6 headline-style searches that find specific companies having those events.
     No year, no seller name. Example: "DTC brand hires head of social media to grow TikTok".
   - `job_titles`: 2 job titles a company posts when it has the need.
   - `company_keywords`: 5–8 short keywords describing buyer companies.
   - `competitors` (domains you are sure of) and `own_domain`.
3. Show the user 3 short lines: **You sell**, **Reaching** (top 4 titles), **Buying signals**. Continue
   without waiting unless something is clearly wrong.

## Step 2: Find companies (one turn, about 10 calls in parallel)

Send all of these together (bodies in `references/treg-calls.md`):
- 6 news searches (last 14 days), one per `news_queries` item.
- 2 job searches (last 7 days), one per `job_titles` item.
- 1 Prospeo company search (fit lane), 1 Hunter Discover call (free).

Then read the big answers with `call_result` field projections.

## Step 3: Pick the 30 best companies

1. **From the news**, keep only a specific, named company that is the subject of the event (the one
   raising, hiring, launching). Skip news sites, investors, list articles, and giant enterprises
   mentioned in passing. Note the event in 20 words or fewer, its date and the article URL.
2. **From the job posts**, keep the employer. Skip staffing and recruiting agencies, universities,
   government, and giant enterprises. The event is "Hiring: <job title>" with the post date.
3. **Find missing websites**: one Prospeo name search for all signal companies that have no domain.
   Accept a match only when its industry and country fit the news. Prospeo often returns a different
   company with the same name. Drop companies you cannot resolve.
4. **Clean up**: lower-case domains, strip `www.`, drop subdomains and platform hosts (apps.apple.com,
   linkedin.com, medium.com...), drop the seller's own domain, competitors and anything the user asked
   to skip, and merge duplicates (a signal row beats a fit row for the same company).
5. **Judge fit** 1–5 for each (5 = clearly the buyer, 3 = plausible, 1 = wrong: competitor, giant
   enterprise when the buyer is small, non-business, news site, investor). Drop anything under 3. If an
   event does not really make the company more likely to buy, keep the company as a fit lead without the
   event. Write a fit reason in 15 words or fewer.
6. **Order**: signal companies first (best fit, then newest event), then fit companies by score. Keep 30
   (25 plus spares for companies where no contact turns up).

## Step 4: Find the right person and their email

1. **People search** (one turn): Prospeo people search across all 30 domains by `target_titles` +
   `fallback_titles`, pages 1–3, plus one call by seniority (founders and C-suite). Read with projections.
   Match rows to companies by the row's company domain **or** website. Prospeo's domain can differ from
   the website (terzocloud.com vs terzo.ai). Keep both as known domains for that company.
2. **Pick per company**, best first:
   - Tier 1: a `target_titles` match (earlier in the list is better).
   - Tier 2: a `fallback_titles` match.
   - Tier 3: founder, CEO, owner or managing director, at companies of about 100 staff or fewer.
   - Tier 4: founder or CEO at a bigger company, only when nobody else exists.
   - Never pick assistants, interns, "assistant to the CEO" style titles, recruiters, engineers,
     investors or board members. A CTO ranks after a CEO unless the buyer is technical.
3. **Companies with nobody**: one Treg people search per company (`treg.people.search`), in parallel.
   These answers are small and need no projection. A row may already carry an email marked valid by the
   provider. You may use it, labelled "Found, provider says valid".
4. **Emails**: one `treg.people.email.find` call per chosen person, in parallel batches of 10, with
   strict checking (see references). Accept an email only when:
   - an email came back, and the check's verdict is valid (label "Verified") or catch-all/unknown
     (label "Catch-all, unconfirmed"), **and**
   - its domain is one of the company's known domains. Any other domain is usually a former employer:
     reject it.
   If no email is accepted, try the next-best person at that company, up to 3 people in total.
5. Keep the first 25 companies in the Step 3 order that have a named contact. Fill up with contact-less
   companies only if fewer than 25 have one, and mark them "No named contact found".

## Step 5: Write the copy

For each of the 25 leads write a first line, email subject, email body, LinkedIn DM and follow-up,
following `references/writing-copy.md` exactly. Use only facts from that lead's event, fit reason and
contact. Write in batches of about 5 leads so nothing gets cut short.

## Step 6: Deliver

1. **Summary line**: "25 leads · N with a fresh signal · M with a checked email · about $X of Treg
   credit". Get $X from a second `balance` call minus the first.
2. **Table in the chat** (compact): #, Company, Why now (event or fit reason), Contact (name, title),
   Email status. Do not paste all the copy into the chat. Show the full copy for the top 3 leads only.
3. **CSV file** named `leads-<seller-domain>-<YYYY-MM-DD>.csv` with the columns in
   `references/writing-copy.md`. Use a UTF-8 BOM so Excel opens it correctly. Put a `'` in front of any
   cell that starts with `=`, `+`, `-` or `@`. Save it where the user can open it: the current folder in
   Claude Code, the outputs folder in Cowork, a downloadable file in chat. If no file can be created,
   give the CSV in one code block.
4. Close with one line: the emails were checked today, and they should still sanity-check each lead
   before sending.

## Connecting Treg

Treg is the one account that pays for every data source (company search, news, job posts, people,
email finding and checking). Explain it like this when the Treg tools are missing:
1. Create a free account at https://treg.to (new accounts get $1 of free credit) and add a few dollars.
2. Connect Treg to Claude. This plugin adds it: in the Claude app, open **Settings → Connectors**, find
   **treg** and press **Connect**. In Claude Code, run `/mcp`, choose **treg**, then **Authenticate**.
   Either way, sign in to Treg in the browser window that opens.
3. Ask again: "Find me 25 leads for <website>".
