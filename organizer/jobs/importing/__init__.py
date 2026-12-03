"""Importing a job posting from a web page (Phase 5, Batch C).

Three parts, each usable on its own:

- extract.py:  HTML text -> ExtractedPosting (no internet, no database)
- sanitize.py: make HTML from another site safe to show; HTML -> plain text
- fetch.py:    download ONE page safely (refuses addresses inside your network)

jobs/services.py puts them together (prepare_import). See docs/adr/0009.
"""
