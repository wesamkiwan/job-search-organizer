"""Importing a job posting from a web page (Phase 5, Batches C and D).

Four parts, each usable on its own:

- extract.py:  HTML text -> ExtractedPosting (no internet, no database)
- sanitize.py: make HTML from another site safe to show; HTML -> plain text
- fetch.py:    download ONE page safely (refuses addresses inside your network)
- capture.py:  read what the bookmarklet sends from the page you have open

jobs/services.py puts them together (prepare_import, prepare_capture).
See docs/adr/0009 and 0010.
"""
