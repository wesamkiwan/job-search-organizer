# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html). Each roadmap phase is a
minor release while the project is in early development (0.x).

## [Unreleased]

### Added

- Run the app on a Windows PC with one double-click: `deploy/windows/Install-Organizer.ps1`
  sets up a data folder, a secret key, the login and desktop/Start menu icons; the icon starts
  Docker Desktop and the app and opens the browser. Data lives outside the container.

## [0.8.0] - 2026-12-04

Tasks and follow-ups, and a Docker image for hosting.

### Added

- Docker image for hosting the app on your own server, built and published by GitHub Actions.
- Tasks page (`/tasks/`, in the sidebar with the number due): tasks and the "Follow up on" dates
  of open applications, grouped into overdue, today, upcoming and no date.
- Add, edit, tick off and delete tasks, on the Tasks page and on each application's page.
- Ticking off a follow-up clears its date and adds it to the application's timeline.

### Security

- Import from link: the app connects to exactly the address it checked, so a hostile DNS server
  can't redirect it into your home network, and a download stops after 20 seconds in total.

## [0.7.0] - 2026-12-04

Phase 5: capturing job postings.

### Added

- Bookmarklet (Settings → Bookmarklet): click "Save job" in the favourites bar on a job ad, and
  "Add posting" opens filled in. It also works where the link import can't read the page, such
  as LinkedIn; there, select the job description first.
- Import from link: paste the link to a job ad and "Add posting" opens filled in (title,
  company, city, employment type, salary and description, as far as the page has them).
  Nothing is saved until you check the form. LinkedIn pages are not downloaded; there, and
  on sites that block apps, the link and the source are filled in.
- Imported descriptions keep their formatting (headings, lists, links). Scripts and
  everything else that could be harmful are removed.
- New source "Indeed".
- New source "Company website" for jobs from sites that aren't in your list of sources.
- Inbox (`/inbox/`, in the sidebar with the number of new postings): new, saved and
  ignored postings in tabs, with search and a source filter. On wide screens the selected
  posting is shown beside the list; rows with a possible duplicate are marked.
- Save, Ignore and Back to New from the inbox and the posting's page, with Undo. A posting
  that has an application keeps the status its stage gives it.
- Keyboard shortcuts in the inbox: `j`/`k` next/previous, `s` save, `i` ignore,
  `a` apply, `o` open the job ad, `e` edit, `u` undo, `/` search, `?` list of shortcuts.
- Job postings have their own pages: add a posting without an application (it starts in
  the inbox), edit it, and see its details, its application and its possible duplicates
  with what happened to them.
- "Apply" on a posting opens the application form for that job, without typing the job
  again.
- Duplicate detection groundwork for job postings: each posting stores its link without
  tracking parameters, the job's id at LinkedIn, StepStone or Indeed (read from the
  link), and a fingerprint of company, title and city (gender notes such as "(m/w/d)",
  legal forms and spelling variants ignored). Filled in automatically on save and for
  existing postings by a data migration.
- The same job id from the same source can be saved only once; the form says which
  posting already has it.
- The admin's posting page lists possible duplicates (same link, same fingerprint or same
  job id).
- `manage.py refresh_posting_identity` recomputes the duplicate signals after the rules
  improved.
- Postings can hold the description as HTML and the raw imported data (used by the
  import).

## [0.6.0] - 2026-12-02

Dashboard visuals.

### Added

- Sparklines in the KPI tiles: each number over the last 12 periods of the same length
  (the current period highlighted), with the values on hover and in the table view.
- "Responses & interviews per week": a line chart of the employer answers and interview
  invitations by the week they came in.

### Changed

- The funnel shows the conversion from step to step ("50% moved on, 1 of 2"), a faint
  track for the part that dropped off, and marks the biggest drop once there is enough
  data.
- "Your numbers" is a dot plot: per field, the averages of all sent applications and of
  the ones with an answer or an interview as dots on the field's own scale.
- "Time in stage" is a dot/range plot: every stay as a dot, the middle half of the stays
  as a band and the median as a tick, on one shared days axis (the median replaces the
  average, which a single long stay can distort).
- Performance tables (source, channel, document, job profile, your fields) mark the
  clearly best response and interview rate ("best"), when at least two groups have
  enough data and there is no tie; the other meters of that column fade a little.

## [0.5.0] - 2026-12-01

Phase 4: custom fields and saved views.

### Added

- Custom fields groundwork: a custom fields app with field definitions for applications,
  job postings, companies and contacts (text, long text, number, money, date, yes / no,
  single and multiple choice, link, email, rating), validated values stored in each
  record's custom data, and settings to rename or hide built-in fields. A field's key and
  type are fixed once it exists; deactivating keeps its data, deleting removes it.
- Custom fields in use: the add / edit forms of applications, job postings, companies and
  contacts show your fields (with their default values on new records), and the detail
  pages show the values. Renamed and hidden built-in fields are applied to the forms and
  detail pages.
- Settings → Fields: add, edit, reorder, deactivate and delete custom fields per record
  type (deleting shows how many records lose a value first), and rename or hide built-in
  fields.
- Application list columns: choose which columns to show and drag them into order,
  including your custom fields of applications and job postings ("Show in the list" adds
  a field by default). Custom fields can be sorted.
- "More filters" on the application list: filters for custom fields marked "Filterable"
  (choices, yes / no, text, number and date ranges). Filters of hidden built-in fields
  disappear.
- Saved views: save the current filters, columns and sort under a name, open them from a
  menu, save changes, delete them, and choose a default view that opens with the list.
- CSV export of the application list: all matching applications with the visible columns.
- Custom fields on the dashboard: "Performance by your fields" groups the sent
  applications by the answers of choice and yes / no fields, "Your numbers" compares the
  averages of number, money and rating fields, and the insights panel compares the
  answers of your fields too.

### Changed

- Delete and remove buttons are red and open a warning dialog with a red confirm button.

## [0.4.0] - 2026-11-28

Phase 3: the analytics dashboard.

### Added

- Dashboard groundwork: an analytics app with date ranges (presets, custom, previous
  period), filters (source, channel, tag, work mode, employment type) and a registry of
  tested metrics: applications sent, response, interview, offer, rejection and ghosting
  rates, days to first response and to offer, active pipeline, follow-ups due and new
  postings.
- Goals such as "10 applications per week", with progress for the current week or month.
- "Counts as interview" and "counts as ghosted" switches on pipeline stages (on for the
  default Interviewing and Ghosted stages).
- The dashboard is the new start page: a filter bar (period presets or a custom range,
  source, channel, tag, work mode, employment type) that updates live, KPI tiles with the
  change against the previous period, a goal meter with a form to set the goal, the
  funnel, applications per week with the goal line, the pipeline by stage and the
  outcomes. Every number and bar links to the applications behind it, and every widget
  can be shown as a table.
- "What works?" widgets: performance by document version (A/B comparison), source,
  channel and job profile (work mode, employment type, seniority), with response and
  interview rates and a "few data" mark below 5 applications; rejections by stage
  reached and reason; average time in each stage; applications by weekday with their
  response rate; an activity calendar; advertised salary ranges vs. your expectation.
- Insights panel: rule-based findings (best vs. worst channel, source and document
  version; silent applications to follow up; behind the weekly goal), shown only with
  enough data.
- Customizable dashboard: drag widgets into another order, switch them between half and
  full width, remove and add them back, or reset the layout.
- CSV export of every widget (semicolon-separated, opens correctly in German Excel).
- Caching of the dashboard data, refreshed automatically when data changes.

## [0.3.0] - 2026-11-27

Phase 2: documents.

### Added

- Documents with versions: document types (7 defaults), documents, immutable versions and a
  record of which version was sent with which application, each with an admin.
- Upload checks (PDF, DOCX, PNG, JPEG; by extension and file content; 10 MB limit) and
  duplicate detection by SHA-256 fingerprint.
- Sent versions can't be deleted; sending a version adds an entry to the application's
  timeline.
- Text and page count read from PDF and Word files at upload (page counts also for
  images), and an `extract_document_text` command for existing versions.
- Document library pages: list with search (also inside the files) and filters, add a
  document with its first file, detail page with the version history (size, date and
  pages per version), upload of new versions, edit, archive and delete.
- Downloads and previews only through a login-protected view, under the original file
  name; files are never served as public media URLs.
- "Documents sent" on the application page: record which versions you sent and when
  (with a timeline entry), and remove a record made by mistake.
- "Used in" on the document page: the applications each version was sent with, with
  their company, date and stage.

## [0.2.0] - 2026-11-27

Phase 1: the application tracker.

### Added

- Companies and contacts, job sources (default Manual, StepStone, LinkedIn), tags and job
  postings, each with an admin.
- Applications with customizable pipeline stages (9 defaults; logic depends on the stage
  category, not its name), a timeline of events, and tasks.
- Service layer for creating, moving, closing and deleting applications and for timeline
  entries, each in one transaction, with tested business rules (backdating, no future dates,
  timeline order, outcome stage, reopening).
- Application list with live search, filters (stage, status, priority, location, work mode),
  sortable columns incl. salary expectation, and pagination.
- Add, edit and detail pages for applications; stage changes, notes and closing from the
  detail page.
- Kanban board with drag and drop between stages (mouse and touch).
- Company and contact pages with search, details and related applications.
- Live date and time in the top bar.
- `seed_demo_data` management command with invented example data.

## [0.1.0] - 2026-11-25

Phase 0: the foundation.

### Added

- uv project with Django 5.2, split settings and `.env` configuration.
- ruff, mypy, pytest, pre-commit and GitHub Actions CI.
- Tailwind CSS design tokens with light and dark mode, HTMX and Alpine.js, base layout and
  UI components (django-cotton).
- Login and logout with a custom user model, and a settings page.
- README and MIT license.

[Unreleased]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.8.0...HEAD
[0.8.0]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/wesamkiwan/job-search-organizer/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/wesamkiwan/job-search-organizer/releases/tag/v0.1.0
