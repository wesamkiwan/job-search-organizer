# ADR 0009: Importing a job from its link, safely

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
Phase 5 lets the user paste the link to a job ad and get the "Add posting" form filled in.
To do that, the server downloads a page chosen by the user and later shows HTML written by
a stranger. That brings two risks:

- **SSRF (server-side request forgery):** a link can point to places only the server can
  reach: the app itself, the home router, or a cloud server's secret keys
  (`169.254.169.254`). Locally the risk is small, but the app will be hosted (Phase 8).
- **XSS (cross-site scripting):** a script in a job description would run in the app with
  the user's login.

Sites also differ in whether they allow apps at all (see
[ADR 0003](0003-job-sources-policy.md)).

## Decision
Three independent modules in `organizer/jobs/importing/`, combined by
`services.prepare_import()`. It never saves anything: the user checks the form first.

1. **Download (`fetch.py`, httpx):** one page per request by the user. Only http/https on
   ports 80 and 443. The host's IP addresses are looked up first, and the link is refused if
   any of them is not public. Redirects (at most 5) are followed by our own code and checked
   the same way. At most 2 MB, HTML only, with an honest User-Agent.
2. **Read (`extract.py`):** the schema.org `JobPosting` data (JSON-LD) that sites publish for
   search engines, else the meta tags. No rules per site and no reading of the visible text.
3. **Clean (`sanitize.py`, nh3):** an allow-list of formatting tags; only links keep
   attributes. Applied when importing and again when showing the description.

Further rules:

- **LinkedIn is never downloaded.** The form opens with the link and the source filled in.
- A site that refuses the download (401, 403, 429) is not tricked or retried: the form opens
  with the link and the source, and a message says why.
- For known job sites, the clean link to the job is downloaded and kept, not the search page
  it was copied from.
- A link that is already saved is not downloaded again.

## Consequences
- One reader works for every site that follows the standard, and survives redesigns. Facts
  that are only in the visible text (often the contract type) are not filled in.
- Large job boards often block server downloads (Indeed did in our test). The bookmarklet
  ([ADR 0010](0010-bookmarklet-without-token.md)) covers them, because it reads the page the
  user already has open.
- **Two gaps were closed before hosting (December 2026, `network.py`):**
  - *DNS rebinding:* a hostile DNS server could answer differently after our check. The app now
    connects to exactly the address it checked.
  - *Slow sites:* the timeout applied to each wait only. The whole download now stops after 20
    seconds.
- httpx has no official option for this, so `network.py` replaces its connection pool. Tests with
  a local server fail if an update of httpx breaks it.
