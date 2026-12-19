# undertone in a container. Linux: run with host networking so the server stays on
# 127.0.0.1 and Spotify's http://127.0.0.1:8888/callback redirect works:
#   docker build -t undertone .
#   docker run --rm --network host -v undertone-data:/data undertone
# The container prints a launch link (with a token) that signs your browser in.
#
# Never set FORWARDED_ALLOW_IPS (or run uvicorn with proxy headers): undertone decides what is local
# from the real peer address, and forwarded headers would let a proxied request look local.
#
# Base image pinned by digest (python:3.12-slim, 2026-12-19). Update deliberately:
#   docker buildx imagetools inspect python:3.12-slim
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UNDERTONE_DATA=/data
RUN useradd --create-home --uid 10001 undertone && mkdir /data && chown undertone /data && chmod 0700 /data
WORKDIR /app
COPY requirements/release.txt requirements/release.txt
RUN pip install --no-cache-dir --require-hashes -r requirements/release.txt
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps .
USER undertone
VOLUME ["/data"]
EXPOSE 8888
CMD ["undertone", "web", "--no-browser"]
