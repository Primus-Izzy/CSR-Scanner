# CSR Scanner with Chromium, for batch scans without installing anything else.
#
#   docker run --rm ghcr.io/primus-izzy/csr-scanner https://example.com
#   docker run --rm -v "$PWD:/data" ghcr.io/primus-izzy/csr-scanner /data/urls.csv -o /data/results.csv
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

# Playwright's bundled Node needs libatomic1, which the slim image lacks. Playwright then installs
# Chromium and the system libraries it needs itself.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && pip install . \
 && python -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

# Run as an unprivileged user; results are written to the mounted /data folder.
RUN useradd --create-home --uid 10001 scanner && mkdir /data && chown scanner /data
USER scanner
WORKDIR /data

LABEL org.opencontainers.image.source="https://github.com/Primus-Izzy/CSR-Scanner" \
      org.opencontainers.image.description="Detect client-side, server-side and hybrid rendering, with Chromium included" \
      org.opencontainers.image.licenses="GPL-3.0-only"

ENTRYPOINT ["csr-scanner"]
CMD ["--help"]
