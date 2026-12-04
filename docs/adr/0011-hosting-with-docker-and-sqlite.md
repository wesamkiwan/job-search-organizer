# ADR 0011: One Docker container with SQLite for hosting

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
The app will run on the user's home server (TrueNAS) behind a reverse proxy that handles HTTPS,
reachable only inside the home network and over a VPN. It has one user
([ADR 0004](0004-single-user-no-ownership.md)). The roadmap planned PostgreSQL and a separate
worker container, mainly for automated searches, which are postponed.

## Decision
- **One container** with gunicorn. WhiteNoise serves the CSS and JavaScript.
- **SQLite** stays the database. The database and the documents live in `/data`, outside the
  container, so updates don't touch them and a backup is a copy of one folder.
- **One process with threads.** The dashboard's cache is in the memory of the process; several
  processes would have separate caches and could show old numbers.
- Migrations run when the container starts.
- GitHub Actions builds the image, checks that it starts, and publishes it on ghcr.io. The image
  contains no data and no secrets.

## Consequences
- Little to look after, and an update means starting the new image.
- The app must be opened over HTTPS; plain `http://server:port` doesn't work, because the login
  cookie is only sent over HTTPS.
- `DATABASE_URL` still allows PostgreSQL later (its driver would have to be added). More
  processes would need a shared cache first.
