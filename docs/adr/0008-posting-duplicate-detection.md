# ADR 0008: Duplicate job postings are detected and shown, not merged

- **Status:** Accepted
- **Date:** 2026-12-02

## Context
The same job ad reaches the app more than once: saved twice by hand, found on StepStone
and again on LinkedIn, or (later) delivered by an API adapter and a job-alert email. Phase
5 adds the URL import and the bookmarklet, which make saving a posting a one-click action,
so duplicates become frequent. The roadmap planned "duplicates update the existing posting
and record the additional source".

Signals available for every posting:

- **The site's job id** (LinkedIn `/jobs/view/4012345678`, StepStone `--12345678-inline.html`,
  Indeed `?jk=...`): exact, but only for known sites, and a re-posted job gets a new id.
- **The link:** the same page has many spellings (`www.`, tracking parameters such as
  `utm_source` or `trk`, `#fragments`, trailing slashes).
- **Company + title + city:** works across sites, but is fuzzy ("Acme GmbH" / "ACME AG",
  "(m/w/d)" / "(w/m/d)", "München" / "Muenchen"), and two real openings can share it.

## Decision
Store three signals on `JobPosting`, computed in `save()` from plain functions
(`organizer/jobs/dedup.py`):

1. `external_id`: the job id read from the link, prefixed with the site
   (`linkedin:4012345678`). A **partial unique constraint** on `(source, external_id)`,
   checked only where `external_id` is set, refuses the same id from the same source;
   `clean()` reports it as a form error first.
2. `canonical_url`: https, lower-case host without `www.`, no fragment, no trailing slash,
   tracking parameters removed, the rest sorted; site rules reduce job links to one form.
3. `fingerprint`: SHA-256 of `company|title|city` after normalising (case, umlauts written
   out, accents and punctuation removed, gender notes and legal forms dropped). A remote
   job without a city uses `remote` as its city. Empty without company or title.

`canonical_url` and `fingerprint` are indexed but **not unique**: a match is shown as a
*possible duplicate* (`selectors.find_duplicates`), and the user decides. Nothing is merged
or overwritten automatically.

## Consequences
- No posting or note is ever lost or changed by a wrong match; the price is that the user
  resolves duplicates by hand (the inbox in Batch B shows them).
- Merging (keeping one posting and recording several sources) can be added later as an
  explicit user action; it would need a "posting sources" table.
- The rules live in one module without database access, so they are cheap to test and
  to improve. After a change, `manage.py refresh_posting_identity` recomputes the stored
  signals; the data migration that filled in existing postings uses the same functions.
- External ids from API adapters (Phase 6) are set directly and have no site prefix, so a
  changed link never removes them; ids read from an old link are replaced or cleared.
- Site rules follow the sites' public link formats and need an update when a site changes
  them; an unknown format only loses the job id, the general link clean-up still applies.
