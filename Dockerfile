# insta-mcp in a container.
#
# The server speaks MCP over stdio, so it is meant to be attached to a client's
# stdin/stdout rather than exposed on a port:
#
#   docker build -t insta-mcp .
#   docker run --rm -i -v ~/.config/insta-cli:/root/.config/insta-cli:ro insta-mcp
#
# Clients can run it too:
#   "command": "docker",
#   "args": ["run","--rm","-i","-v","/home/you/.config/insta-cli:/root/.config/insta-cli:ro","insta-mcp"]
#
# The session mount is read-only on purpose: the container only ever needs to
# READ the session. Log in on the host with `insta-mcp-login` first.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Only what the build needs; the package pins its own runtime deps.
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir .

# Downloads and caches land here; mount a volume if you want them to persist.
ENV INSTA_MCP_DL=/data/dl \
    INSTA_MCP_STORE=/data/store \
    INSTA_MCP_CACHE=/data/cache
RUN mkdir -p /data/dl /data/store /data/cache

# Drop privileges. The session file must be readable by this uid — with a 0600
# 1000:1000 file, run with --user 1000:1000 instead of relying on this default.
RUN useradd --create-home --uid 10001 mcp \
    && chown -R mcp:mcp /data
USER mcp

# No EXPOSE: stdio transport, not a network service.
ENTRYPOINT ["insta-mcp"]
