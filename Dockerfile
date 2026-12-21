# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY pipeline/requirements.txt pipeline/
RUN python -m pip install --no-cache-dir -r pipeline/requirements.txt

RUN groupadd --gid 10001 pipeline \
    && useradd --uid 10001 --gid pipeline --no-create-home pipeline \
    && install -d -o pipeline -g pipeline /app/pipeline/.gemini-upload /app/pipeline/logs
COPY pipeline/*.py pipeline/

FROM base AS test
COPY pipeline/requirements-dev.txt pipeline/
RUN python -m pip install --no-cache-dir -r pipeline/requirements-dev.txt
COPY pipeline/tests/*.py pipeline/tests/
USER pipeline
ENTRYPOINT ["python", "-m", "pytest"]
CMD ["-q", "-p", "no:cacheprovider", "pipeline/tests"]

FROM base AS runtime
USER pipeline
ENTRYPOINT ["python", "-m", "pipeline.main"]
CMD ["--dry-run"]
