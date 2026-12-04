# ADR 0010: The bookmarklet hands over jobs through the app's own page

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
LinkedIn must not be downloaded by the app, and large job boards often refuse it
([ADR 0009](0009-url-import-safety.md)). A bookmarklet can read the page the user already has
open. The roadmap planned an endpoint that job pages post to, protected by a token.

Posting directly from a job page has problems: the site's Content Security Policy can block
it, the login cookie isn't sent with it (`SameSite=Lax`), and a token inside the bookmarklet
could be read by the scripts of every page it is used on.

## Decision
- The bookmarklet opens `/postings/capture/` in a new tab, with the job data after `#`.
  Browsers don't send that part to the server.
- A script on that page posts the data with the normal login and CSRF token. There is no
  access token and no endpoint that other websites may post to.
- It sends only the link, the tab title, a few meta tags, the JSON-LD job data, the text the
  user selected, and on LinkedIn and Indeed the texts of the links to the job and the company. The server checks every value and cleans the description.
- As with the link import, nothing is saved until the user checks the form.
- There are no rules for a site's page layout. On LinkedIn, the title and company come from the
  tab title, and the description from the selected text.

## Consequences
- No secret to create, store or replace.
- Another website can open the capture page with made-up data. The user then sees a filled-in
  form they didn't ask for, and it replaces an import that is still waiting to be saved.
- On search pages that show the job beside the list, the tab title and hidden data describe the
  search. There, the title and company come from the page's links to them, which are found by
  their addresses. If a site changes those addresses, the two fields stay empty.
- The bookmarklet contains the app's address, so it must be installed again when that changes.
