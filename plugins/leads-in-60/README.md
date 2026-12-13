# Leads in 60 (Claude plugin)

Give Claude your website. Claude finds about 25 companies that need what you sell right now, the right
person at each one and a checked work email. It also writes the outreach for every lead.

Install in Claude Code:

```
claude plugin install leads-in-60 --marketplace riddhimaaan/leads-in-60
```

For setup in the Claude app, connecting Treg and using the plugin, read the [main README](../../README.md).

## Components

| Component | What it does |
|---|---|
| Skill `find-leads` | The procedure: read the site, find companies, select people, check emails, write copy |
| Connector `treg` | Treg's hosted connector (`https://treg.to/mcp`), used for each data lookup |
