# The organizer as a Docker image. Two steps: "build" has the tools to install the libraries
# and create the CSS; the final image only gets the results, so it stays small.

FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
WORKDIR /app
# The libraries go into /venv, outside /app, where Tailwind looks for class names.
ENV UV_PROJECT_ENVIRONMENT=/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# Libraries first: Docker reuses this step as long as these two files don't change.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --group prod
COPY . .
ENV PATH=/venv/bin:$PATH DJANGO_SETTINGS_MODULE=config.settings.production
# These values are only used while building. The real ones are set when the app starts.
RUN DJANGO_SECRET_KEY=build DJANGO_ALLOWED_HOSTS=build     sh -c "python manage.py tailwind build && python manage.py collectstatic --noinput"     && rm -rf .django_tailwind_cli

FROM python:3.13-slim
LABEL org.opencontainers.image.source=https://github.com/wesamkiwan/job-search-organizer
WORKDIR /app
COPY --from=build /venv /venv
COPY --from=build /app /app
# /data holds everything that must survive an update: the database and your documents.
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1     DJANGO_SETTINGS_MODULE=config.settings.production     DATABASE_URL=sqlite:////data/db.sqlite3 DJANGO_MEDIA_ROOT=/data/media
RUN mkdir /data && chown 568:568 /data
VOLUME /data
# Not root. 568 is the "apps" user of TrueNAS, so it may write to the app's dataset.
USER 568:568
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s CMD ["python", "docker/healthcheck.py"]
# ONE worker (process) with threads: the dashboard's cache lives in the memory of the process.
# exec: gunicorn takes the place of the shell, so it receives Docker's stop signal.
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers 1 --threads 8 --timeout 60 --worker-tmp-dir /dev/shm --no-control-socket --access-logfile -"]
