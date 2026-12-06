# Weekly sections audit: structure against the published issues (read-only, 2026-12-06)

Scope: whether each weekly section's structure in the tool matches what the issues actually print. Read from `main`
(`9ca24c9f`) and from three consecutive published issues. Nothing was changed or run; no figures, confidential data or
article text are quoted, only heading labels and chart captions.

The weekly registry's headings and chart titles carry the comment "read from #38.2026", published 2026-09-27. That is
ten weeks old, which is why this was worth checking.

## What was compared

| Issue | Published | Used for |
| --- | --- | --- |
| id 902 | 2026-12-06 | the current structure, and the first weekly of a month |
| id 901 | 2026-11-29 | a mid-month weekly |
| id 900 | 2026-11-22 | a second mid-month weekly, for heading wording |

Tool side: `report_sections.SECTIONS` (`subsections`, `charts`) and each section's steps.

**Read `subsections` for what it is.** It is consumed in one place only, `api/routers/overview.py`, which serves it to
the screen as a description of what a section contains. It is not what the draft prints. A section's drafted headings
come from its builder, so a difference between `subsections` and an issue is a stale screen label, not a wrong
document. Where that distinction matters below, it is said.

## The finding that matters most: the first weekly of a month is a different shape

A mid-month weekly matches the tool well. The first weekly of a month does not.

On 2026-11-29 Fixed Income printed the tool's seven headings in the tool's order, plus one inflation projection
highlight. No PMI, no MPC, no Budget Policy Statement, no Secondary Bond Market, no monthly highlights.

On 2026-12-06 the same section also printed, after Weekly Highlights: a November inflation highlight, Stanbic's
November PMI, the December MPC meeting highlight (with three sub-points of its own), the 2027 Budget Policy Statement
highlight, and a "Notably Monthly Highlights Include;" block. Equities likewise ended with "Notable highlights for
November 2026". A Secondary Bond Market part also appeared, which 29 November did not have.

The tool models none of this, in any section. It is not drift in the weekly's own structure: it is a month-boundary
variant the registry has no concept of. Every one of those blocks is a correction an analyst has to make by hand on
the first issue of each month, which is also the issue the acceptance threshold will be measured on if a qualifying
week lands at a month start.

This is the same content the Monthly report type is being built for, so the two should be designed together rather
than twice.

## Fixed Income

Tool: `Money Markets, T-Bills Primary Auction:` / `T-Bonds Primary Market:` / `Money Market Performance:` /
`Liquidity:` / `Kenya Eurobonds:` / `Kenya Shilling:` / `Weekly Highlights`.

Mid-month that is right, in that order.

- **The T-bonds heading is not stable in the source.** 22 Nov printed "T-Bonds Primary Auction:", 29 Nov "T Bonds
  Primary Auction", 6 Dec "T-bonds Primary Market". The tool prints one fixed wording. Nothing to fix until the team
  says which is intended; worth asking rather than guessing, because all three are in print.
- **Secondary Bond Market** is absent from the weekly registry. It appeared on 6 Dec and not on 29 Nov. The quarterly
  registry already has "Secondary Bond Market Activity:", so the part exists in the codebase for another report type.
- **Charts printed that the tool does not list:** the yield curve movement, and bond turnover over the past 12 months.
  On the month-start issue, also inflation over five years and the PMI trajectory.
- **A chart the tool lists that did not print on 6 Dec:** months of import cover.
- Chart captions differ in wording while meaning the same thing ("over the last year" against "for the past one
  year"; "over the last two years" against "from December 2024 to December 2026"). The second form names the window,
  which the first does not.

Note: the second chart group is already recorded in CLAUDE.md as on hold until the team confirms each published
chart's block and definition. The yield curve and bond turnover charts are not in that group and are printing weekly.

## Equities

Tool: `Market Performance:` / `Universe of Coverage:` / `Weekly highlights` / `Listed banks and insurers`.

- **The results blocks are the big gap.** 22 Nov ran, under Weekly Highlights, one block per company: "Equity Bank
  Q3'2026 Financial Performance" then "Key Take-Outs:", then the same for Family Bank, KCB Group and Standard
  Chartered. 6 Dec ran "HFCB Q3'2026 Financial Performance" with "Summary Performance" and "Asset Quality" under it.
  The tool has no repeating per-company structure at all. `Listed banks and insurers` is a different thing: one flat
  heading, written from each company's own website.
- The sub-headings inside a results block are not the same from issue to issue ("Key Take-Outs:" against "Summary
  Performance" and "Asset Quality"), so the shape needs the Equities analyst's rule, which is the 11 Dec milestone.
- **"Notable highlights for November 2026"** (month start) is not modelled.
- Order varies: 22 Nov showed Market Performance then Weekly Highlights with no Universe of Coverage between them;
  6 Dec showed Universe of Coverage before Weekly Highlights.

## Real Estate

Tool: `Industry reports` / `Residential sector` / `Land` / `Hospitality and Tourism` / `Mixed-use developments` /
`Infrastructure` / `REITs`.

6 Dec printed Industry Report, Residential sector, Hospitality Sector, Infrastructure Sector, and Real Estate
Investments Trusts with a "REITs Weekly Performance" part under it.

- Land and Mixed-use developments did not print. That is expected behaviour, not a fault: a sector with no snip is
  left out and named.
- **The drafted sector headings are already right.** `real_estate/review_run.py` maps each sector to the issue's own
  group heading (Residential Sector, Hospitality Sector, Infrastructure Sector, Land Sector), read from issues 891,
  893, 894 and 895. The registry's `subsections` wording differs from the issue ("Industry reports", "Hospitality and
  Tourism", "REITs") but that is the screen's description and never reaches the document. Worth aligning so the
  screen stops describing the section in names the report does not use; it is not a drafting fault.
- **The REITs heading does differ in the draft.** The builder prints "Real Estate Investment Trusts (REITs)"; 6 Dec
  printed "Real Estate Investments Trusts", with a "REITs Weekly Performance" part under it. One word, and the
  bracketed suffix. Seen in one issue only, so confirm against another before changing it.
- **The REITs chart is not modelled.** 6 Dec printed a chart of Kenya USP REITs inception and YTD performance. The
  Real Estate entry declares no charts at all.
- The sectors that print carry named story sub-headings of their own under them. The tool treats a sector as one
  block.

## Digital Payments

Tool: no `subsections` and no `charts` declared; the steps say four highlights from company investor pages, then the
stock table.

- **The highlights in print are sector news, not investor-relations pages of the tracked companies.** 6 Dec printed
  three: a Visa acquisition, a Luno and Circle partnership, and a Banco do Brasil and Wise partnership. Two of those
  name companies that are not in the tracked list at all. The tool drafts IR-first from the five tracked companies.
- **Three highlights printed, the tool drafts four.** Whether four is a rule or a maximum is not recorded anywhere.
- "Digital Payments Stock Performance" printed as a heading; the tool declares no subsections, so the review screen
  shows no expected structure for this section.

## Focus of the Week

Not assessed. The section did not fall inside the parts of the issues that were read. The tool does not draft Focus
text by design, so the structural question here is only whether the contents list and the carried disclaimer match.

## Company Updates

Printed in all three issues and correctly absent from the tool: the CT team writes it after the export.

## What this splits into

**Code fixes, no outside answer needed:** aligning the Real Estate `subsections` labels with the names the report
uses, so the screen stops describing the section in other words; declaring the REITs chart; giving Digital Payments
its subsections so the review screen shows an expected structure. All three are screen-level and change no draft.

**Needs an answer from the investments team first:** which T-bonds heading is intended, since three wordings are in
print; whether Secondary Bond Market belongs in the weekly or only at a month start; the shape of an Equities results
block and which results qualify (already the 11 Dec milestone); whether Digital Payments highlights are IR-first on
tracked companies or sector-wide, and whether four is a rule or a cap; whether months of import cover still prints.

**A design decision, not a fix:** the month-start variant. It affects at least Fixed Income and Equities, it recurs
every month, and it overlaps the Monthly report type that is already registered with stub sections. Deciding these
together is cheaper than building the weekly variant now and the Monthly separately later.

## Not covered by this audit

Figures, wording and checking rules. This looked only at which parts a section has, in what order, and what charts it
carries. A part that is present and wrong is out of scope here.
