import type { FieldHint, JobAid, PageKey } from "./help";

/**
 * What each job aid says, written for an analyst in their first week: the words the screens use are explained where
 * they first appear (section, draft, flagged, not auto-verified, approve, export).
 *
 * Anchors are selectors the pages already carry (`#chat-week`, `[data-card="prepare_draft"]`) wherever one exists, so
 * adding a step needs no change to the page. A step whose anchor is not on screen is skipped, which is what lets one
 * section tour serve all five sections and both the prepare and the conversation view.
 */
export const JOB_AIDS: Record<PageKey, JobAid> = {
  "chat.picker": {
    key: "chat.picker",
    label: "Choosing a section",
    purpose: "The start of a week's work: pick the report and the week, then open the section you are drafting.",
    does: [
      { what: "Choose the report and its week", how: "Report type is Weekly unless you are drafting a Markets Review. A week is named by the Friday it ends on." },
      { what: "Open a section", how: "Each of the five sections is its own piece of work. Whole report opens the first one that is ready." },
      { what: "See where the week stands", how: "The panel on the right counts the sections by state and lists whatever is waiting on you." },
      { what: "Export the approved week", how: "The Word export builds the whole week as one file." },
    ],
    watch: [
      "A section marked Not available yet is blocked. The sentence beside it says what would unblock it.",
      "The tool never approves anything. You approve each section yourself, one at a time.",
      "The Word export takes every finished draft, approved or not, so read the states before you send it on.",
      "The week to draft is always your choice. The tool never moves it forward for you, not even after a week is fully approved.",
    ],
    tour: [
      {
        id: "type",
        anchor: "#chat-type",
        title: "Report type",
        body: "Weekly is the report that goes out every Friday. The others are the quarterly, half-year and annual Markets Reviews, and companion research reports, which ride inside a weekly issue.",
      },
      {
        id: "week",
        anchor: "#chat-week",
        title: "The week you are drafting",
        body: "Weeks are named by the Friday they end on, and one week's inputs are filed under that label. Changing the week here changes everything below it.",
      },
      {
        id: "sections",
        anchor: 'section[aria-labelledby="chat-sections"]',
        title: "The five sections",
        body: "Fixed Income, Equities, Real Estate, Digital Payments and Focus of the Week. Each one is its own job with its own sources, its own draft and its own approval. Start with whichever you have the inputs for.",
        side: "top",
      },
      {
        id: "figures",
        anchor: '[aria-label="This report in figures"]',
        title: "Where the week stands",
        body: "Counted from the same payload the cards are built from, so these figures can never disagree with them. A dash means not known yet; it is never a guess.",
        side: "left",
      },
      {
        id: "attention",
        anchor: '[aria-labelledby="chat-attention"]',
        title: "Needs your attention",
        body: "Sections holding flagged figures or a rejected draft. Click one to go straight to it.",
        side: "left",
      },
      {
        id: "aside-sections",
        anchor: '[aria-labelledby="chat-aside-sections"]',
        title: "Every section, with its state",
        body: "Open, resume or re-draft a section from here. Drafting again keeps the earlier review saved and makes the new one current and undecided.",
        side: "left",
      },
      {
        id: "export",
        anchor: '[aria-labelledby="export-title"]',
        title: "The Word export",
        body: "Builds the approved week as one Word document for the coordinator. Its Executive Summary prints each section's items on their own lines, ending with a semicolon. A draft made in dev mode carries a DEV MODE watermark and must never be sent on.",
        side: "left",
      },
    ],
  },

  "chat.section": {
    key: "chat.section",
    label: "Working a section",
    purpose: "One section from end to end: gather its sources, type the figures only you can know, create the draft, then review every figure the tool flagged.",
    does: [
      { what: "Give the section its sources", how: "Upload the week's documents, or let the tool fetch the public ones itself." },
      { what: "Type your own figures", how: "Anything that comes off a confidential workbook, a login or your own judgment." },
      { what: "Create the draft", how: "Drafting runs in the background. You can leave the page and come back to it." },
      { what: "Review and decide", how: "Work through the flagged items, then approve or reject the draft as a whole." },
    ],
    watch: [
      "Flagged means the draft does not equal its own source after rounding. Check the figure against the source, not the wording.",
      "Not auto-verified is not a failure. It is a figure nobody could check mechanically, usually one you typed.",
      "In a week the Monetary Policy Committee met, Fixed Income adds CBK's decision from its press release. Add the release's detailed points and Cytonn's own view yourself.",
      "With no equities workbook, gainers and losers come from the NSE price lists, and the year-to-date totals go on from last week's published issue. Both are flagged: check them against the team's own sheet. The week's foreign position still needs KCB's five daily reports.",
      "Real Estate's REIT changes use NSE's unrounded prices, so they can differ slightly from the published issues: the note under the paragraph says by how much. Units traded to date go on from last week's issue; check them when flagged. A sector with no snip is simply left out, with nothing to accept. The summary ends with the REIT prices line. News you did not upload as a snip is not in the draft: add it yourself.",
      "Nothing in a draft is recalled from memory. Every figure traces to a document listed under Source documents.",
      "Approve only once you have read every flagged item: the tool asks you to acknowledge how many there were.",
      "A draft made in dev mode is marked DEV MODE and can never be emailed or published.",
      "The Word file is plain report text: no source links, no [1] markers and no dashes, and drafted figures read 1.2 mn, USD 200.0, Kshs 2.5 bn, 2.0%. Where each fact came from stays here, on the review.",
    ],
    tour: [
      {
        id: "title",
        anchor: "#chat-title",
        title: "The section you are in",
        body: "The rail on the left lists the other four and the state of each, so you can move between them without coming back here.",
      },
      {
        id: "sources",
        anchor: '[data-card="prepare_sources"]',
        title: "1. Source documents",
        body: "What the draft will be built from. Upload the week's files here, or use the fetch buttons for the public ones. Nothing is drafted from a document that is not on this list.",
      },
      {
        id: "inputs",
        anchor: '[data-card="prepare_inputs"]',
        title: "2. The figures only you have",
        body: "The cells the tool cannot read for itself, from a confidential workbook or your own call. A figure you type is kept exactly as typed and shows in the review as not auto-verified.",
      },
      {
        id: "draft",
        anchor: '[data-card="prepare_draft"]',
        title: "3. Create draft",
        body: "Starts the run. The tool fetches, writes and then checks every figure against its own source. It hands you a review; it never approves anything.",
      },
      {
        id: "live",
        anchor: '[data-card="live"]',
        title: "What you can do now",
        body: "Read fresh from the server each time it changes, so these buttons never act on a stale picture of the section. Whatever is next for this section appears here.",
        side: "top",
      },
      {
        id: "facts",
        anchor: '[data-tour="conversation-facts"]',
        title: "This conversation",
        body: "Read-only facts: the section, the week, and what the run has spent so far. Nothing here needs pressing.",
        side: "left",
      },
    ],
  },

  mmf: {
    key: "mmf",
    label: "MMF Daily Ranking",
    purpose: "Turn a newspaper's money market fund table into the ranked one-page PDF, one day at a time.",
    does: [
      { what: "Upload the day's snip", how: "A PNG or JPEG of the fund table, with the date and the newspaper's name." },
      { what: "Read it", how: "The tool reads the table by OCR. It takes about a minute." },
      { what: "Correct what it could not read", how: "Type any unreadable cell, decide on funds that are not on the list, and ignore duplicate rows." },
      { what: "Generate the PDF", how: "Offered only once nothing is left unresolved." },
    ],
    watch: [
      "OCR is a reading, not a source. Check every rate against the snip above the table before you generate the PDF.",
      "A fund that appears twice must be ignored on one of its rows, or it is ranked twice.",
      "Rates are kept exactly as read or typed. The tool rounds only when it prints.",
      "Each day stands on its own. Correcting one day changes nothing about another.",
    ],
    tour: [
      {
        id: "day",
        anchor: '[data-tour="mmf-day"]',
        title: "The day",
        body: "Pick the day the table was printed. Choosing a day loads whatever has already been done for it, so you can come back to an unfinished one.",
      },
      {
        id: "source",
        anchor: '[data-tour="mmf-source"]',
        title: "The newspaper",
        body: "Name the paper you took the snip from. It is printed on the PDF as the source of the rates.",
      },
      {
        id: "upload",
        anchor: '[data-tour="mmf-upload"]',
        title: "Upload snip",
        body: "A PNG or JPEG of the fund table. Crop it tightly: the cleaner the snip, the fewer cells you will have to type by hand.",
      },
      {
        id: "snip",
        anchor: '[data-tour="mmf-snip"]',
        title: "The snip stays beside the rows",
        body: "Keep it in view while you check. This is what every rate below is compared against.",
      },
      {
        id: "rows",
        anchor: '[data-tour="mmf-rows"]',
        title: "The rows the tool read",
        body: "The lines above the table say what is still unresolved: cells it could not read, funds not on the list, and duplicates. Generate PDF appears only once none are left.",
      },
      {
        id: "pdf",
        anchor: '[data-tour="mmf-pdf"]',
        title: "The one-page PDF",
        body: "View it before you download it. This ranking is what goes into the report.",
      },
      {
        id: "history",
        anchor: '[data-tour="mmf-history"]',
        title: "Earlier days",
        body: "Click any row to go back to that day. Its PDF is still there.",
        side: "top",
      },
    ],
  },
};

export const aidFor = (key: PageKey): JobAid => JOB_AIDS[key];

/** The one-line answers behind the small "?" beside a control, keyed by the control's own id or hook. */
export const FIELD_HINTS: Record<string, FieldHint> = {
  "chat-type": {
    label: "Report type",
    body: "Weekly is the Friday report. The others are the quarterly, half-year and annual Markets Reviews, and companion research reports, which ride inside a weekly issue as its Focus of the Week.",
  },
  "chat-week": {
    label: "Week",
    body: "Weeks are named by the Friday they end on, and one week's inputs are filed under that label. The tool never moves this on for you: the week to draft is always your choice.",
  },
  "mmf-source": {
    label: "Newspaper",
    body: "The paper you took the snip from. It is printed on the PDF as the source of the rates.",
  },
  "mmf-upload": {
    label: "Upload snip",
    body: "A PNG or JPEG of the fund table. Crop it tightly: the cleaner the snip, the fewer cells you will have to type by hand.",
  },
};

export const hintFor = (name: string): FieldHint | null => FIELD_HINTS[name] ?? null;
