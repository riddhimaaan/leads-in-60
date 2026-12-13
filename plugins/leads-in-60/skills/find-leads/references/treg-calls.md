# Treg calls

Every call uses the Treg `call` tool: `endpoint_id`, `params` (the request body), optional `headers`, and
`max_cost_usd`. Prices are from a real run in December 2026. A full run costs about $0.40–$0.80.

Replace `<...>` with values from the buyer profile. `<14 days ago>` and `<7 days ago>` are ISO dates
(`YYYY-MM-DD`) counted back from today.

## Reading big answers

Prospeo searches (company and people) and job searches return 100–250 KB, mostly fields you do not need.
Never read them whole:

1. Take the `call_id` from the answer. It is the first field, so it is visible even when the answer is
   cut off or saved to a file.
2. Call `call_result` with `call_id`, `fields` (the paths listed below) and `max_items` (25). The result's
   `body_text` holds only those fields, usually 2–6 KB.
3. **Routed calls** (ids starting `treg.`, such as `treg.companies.jobs.search`): the parent call stores
   no answer. Read the child that answered, `<call_id>:r0` when the first provider hit. If `r0` is
   empty, call `call_result(call_id)` without fields and use the child in `children` whose status is 200
   and `has_result` is true.

News searches, Treg people searches and email finds are small (3–10 KB). Read them directly.

## Step 2: Find companies

### News: `exa.web.search.news` (about $0.007 each, cap 0.02)

```json
{"query": "<news query>", "category": "news", "numResults": 10,
 "startPublishedDate": "<14 days ago>", "contents": {"highlights": {"maxCharacters": 300}}}
```
Read `body.results[]`: `title`, `url`, `publishedDate`, `highlights[]`. Many results are foreign-language
or about giant brands, so expect to keep only 1–4 companies per search. Job-board pages (for example
mediabistro.com/jobs/...) are good hiring signals: the employer is named in the title.

### Job posts: `treg.companies.jobs.search` (about $0.03 each, cap 0.08)

```json
{"title": "<job title>", "posted_within_days": 7, "limit": 20, "location": "<first country>"}
```
Header: `{"X-Treg-Route-Strict-Filters": "1"}`. The answer is large, so read the child `<call_id>:r0`.
The usual provider is Hirebase, with fields:
`jobs[].company_name`, `jobs[].company_link` (the company's domain or URL), `jobs[].job_title`,
`jobs[].date_posted`. If those paths come back missing, read the answer's `outline` and pick the
matching names. The same company often appears several times: keep it once.

### Fit lane: `prospeo.companies.search` (about $0.025 per page, cap 0.05)

```json
{"page": 1, "filters": {
  "company_keywords": {"include": ["<keyword>", "..."], "include_all": false},
  "company_industry": {"include": ["<LinkedIn industry>", "..."]},
  "company_headcount_custom": {"min": <min>, "max": <max>},
  "company_location_search": {"include": ["<country>", "..."]}}}
```
Projection: `results[].company.name`, `results[].company.domain`, `results[].company.employee_count`,
`results[].company.industry`, `results[].company.location.country`, `pagination.total_page`.

- `INVALID_FILTERS` with `filter_error` naming a value (for example "Invalid industry(s) ...
  ['Media and Telecommunications']"): remove that value and send again once. If the filter keeps failing,
  drop the whole filter, in this order: location, industry, headcount.
- Results lean toward larger companies (300–1000 staff). Fit leads rank after signal leads anyway.

### Fit lane 2: `hunter.x.discover-companies` (free, cap 0.02)

```json
{"query": "<buyer sentence> in <countries>", "limit": 50,
 "headcount": ["11-50", "51-200", "201-500", "501-1000"]}
```
Headcount buckets: 1-10, 11-50, 51-200, 201-500, 501-1000, 1001-5000, 5001-10000, 10001+. Pick the ones
that overlap the profile. Rows are `body.data[]` with only `organization` and `domain`. Hunter often
returns big holding companies and networks (WPP, Publicis...). Judge them hard in Step 3.

## Step 3: Missing websites: `prospeo.companies.search` by name (cap 0.05)

```json
{"page": 1, "filters": {"company": {"names": {"include": ["<name>", "<name>", "..."]}}}}
```
Same projection as the fit lane. Up to 100 names in one call. **Check every match**: in testing,
"Every" (an AI media company) matched a financial-services firm, and "MediaLabs" (a US creator network)
matched a Spanish tech firm. Accept a match only when its industry and country fit the news. Otherwise
drop the company.

## Step 4: People and emails

### `prospeo.people.search` (about $0.025 per page, cap 0.05)

By title, pages 1, 2 and 3 in parallel (one page holds 25 people, and some companies fill a page alone):
```json
{"page": <1|2|3>, "filters": {
  "company": {"websites": {"include": ["<domain>", "... up to 30"]}},
  "person_job_title": {"include": ["<target and fallback titles>"],
    "exclude": ["Intern", "Engineer", "Developer", "Designer", "Analyst", "Assistant", "Coordinator",
                "Recruit", "Account Executive", "Sales Development", "Student", "Freelance",
                "Advisor", "Investor", "Board Member"],
    "match_mode": "CONTAINS"}}}
```
By seniority, page 1:
```json
{"page": 1, "filters": {"company": {"websites": {"include": ["<domains>"]}},
  "person_seniority": {"include": ["Founder/Owner", "C-Suite"]}}}
```
Projection: `results[].person.full_name`, `results[].person.current_job_title`,
`results[].person.linkedin_url`, `results[].company.domain`, `results[].company.website`.
`pagination.total_page` says how many pages exist. Stop at 3.

### `treg.people.search` (free to about $0.002, cap 0.03)

For a company with nobody from Prospeo:
```json
{"company_domain": "<domain>", "title": ["<top target title>", "Head of Marketing", "CEO"], "limit": 5}
```
Header: `{"X-Treg-Route-Strict-Filters": "1"}`. Rows are in `body.output.people[]`: `name`, `title`,
`company_domain`, `profile_url`, sometimes `email` and `email_status`. Skip rows whose `company_domain`
is a different company. An empty `people` list is a free miss.

### `treg.people.email.find` (about $0.004–$0.012 each, cap 0.03)

```json
{"domain": "<company domain>", "full_name": "<name>", "linkedin_url": "<linkedin url if known>"}
```
Header: `{"X-Treg-Route-Verify": "strict"}`. This checks every address found and moves on to the next
provider when the check says invalid.
- Found: `body.output.email`. Check verdict: `body._treg.verification.verdict`. The verdict wins over
  the provider's own `verified` flag.
- `valid` → "Verified". `catch_all`, `accept_all`, `risky` or `unknown` → "Catch-all, unconfirmed".
  `invalid` or no email → no email.
- `body._treg.domain_match: false` means the address is at another domain. Keep it only if that domain
  is one of the company's known domains (Prospeo domain, website, job-post domain). In testing,
  anna@terzocloud.com was right for terzo.ai, but stacy@flexfit.com and robert@sandiacasino.com were
  former or wrong employers.
- In testing, 23 of 26 people got a checked email. Expect most misses at companies whose people have
  old LinkedIn data. Try the next-best person there.
