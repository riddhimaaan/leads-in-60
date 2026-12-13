# Leads in 60

Give Claude your website. Claude finds about 25 companies that need what you sell right now, the right
person at each one and a checked work email. It also writes the outreach for every lead. You get the
list in the chat and as a spreadsheet (CSV file) that you can import into any outreach tool.

This is a Claude plugin. You install it once. After that you ask Claude for leads. You do not
download, run or keep open any app.

## What you need

- **Claude**: the desktop app, claude.ai or Claude Code.
- **A Treg account** ([treg.to](https://treg.to)): Treg supplies the data (company search, news,
  job posts, people search and email checks). New accounts get $1 of free credit. One run costs about
  $0.40 to $0.80.

You do not need any other account or API key. Claude does the thinking and the writing.

## Set it up (one time, about 2 minutes)

**1. Install the plugin**

- **Claude app:** go to **Customize → Plugins → Add marketplace**. Type `riddhimaaan/leads-in-60`,
  then install **leads-in-60**.
- **Claude Code:** paste this command into your terminal:

  ```
  claude plugin install leads-in-60 --marketplace riddhimaaan/leads-in-60
  ```

**2. Connect Treg**

- **Claude app:** go to **Settings → Connectors → treg → Connect**, then sign in to Treg.
- **Claude Code:** type `/mcp`, select **treg**, select **Authenticate**, then sign in to Treg.

## Use it

Ask Claude:

> Find me leads for https://yourcompany.com

If you do not have a website, describe your offer:

> Find leads. We build outbound email systems for B2B SaaS companies with 10–200 staff in the US.

You can also give the job titles that you want to reach, a country and companies to skip. A run takes
about 5 to 10 minutes.

## What you get

- About 25 leads. Companies with a recent buying signal come first: they raised money, are hiring
  for a related role, launched something or have a new leader. Companies that only fit your profile
  come after them.
- For each lead:
  - The reason to contact them now, with a link to the source.
  - The contact's name and job title.
  - Their work email, and whether it passed a check today.
  - Their LinkedIn profile.
  - Four pieces of copy: a first line, an email, a LinkedIn message and a follow-up.
- A CSV file with all of this information.

## Questions

**What does it cost?** You pay only for the Treg data, about $0.40 to $0.80 per run. Before Claude
starts, it checks your Treg balance. If the balance is less than $0.50, Claude stops and tells you.

**Claude says that it cannot find Treg.** Do step 2 of the setup again (Connect Treg).
