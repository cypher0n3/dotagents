# Runs the PowerShell installer tests where PowerShell 7 is not installed
# locally. `just test-powershell-container` builds this image and mounts the
# repository read-only.
# The tests are Python, so the image adds python3 to PowerShell, and git,
# which the external skills helper needs to tell tracked skills apart.
# The Hermes tests run the real Hermes CLI, copied from the official Hermes
# image at a pinned release; its install is self-contained under /opt/hermes.
# Microsoft publishes the PowerShell image below for amd64 only, so Hermes must
# be the amd64 build too.
FROM --platform=linux/amd64 docker.io/nousresearch/hermes-agent:latest AS hermes

FROM mcr.microsoft.com/powershell:7.5-ubuntu-24.04

RUN apt-get update \
    && apt-get install --yes --no-install-recommends python3 git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=hermes /opt/hermes /opt/hermes
# The Hermes image's /opt/hermes/bin/hermes switches to a user this image does
# not have, so PATH gets the program it wraps. Its environment reaches the
# interpreter bundled under /opt/hermes through /usr/local/bin/python3, which
# would shadow this image's python3, so it points at the bundled one directly.
# Hermes compiles its Python into PYTHONPYCACHEPREFIX, and the tests forbid
# writing bytecode, so one warm-up run here saves recompiling it on every call.
ENV PYTHONPYCACHEPREFIX=/opt/hermes-pycache
RUN python=$(echo /opt/hermes/tools/python-*/bin/python3.14) \
    && ln -sfn "$python" /opt/hermes/.venv/bin/python \
    && sed -i "s#^home = .*#home = $(dirname "$python")#" /opt/hermes/.venv/pyvenv.cfg \
    && ln -s /opt/hermes/.venv/bin/hermes /usr/local/bin/hermes \
    && mkdir /tmp/hermes-warmup \
    && echo '{}' > /tmp/hermes-warmup/config.yaml \
    && HERMES_HOME=/tmp/hermes-warmup HOME=/tmp/hermes-warmup hermes config set personalities.warmup '{"description": "d"}' \
    && HERMES_HOME=/tmp/hermes-warmup HOME=/tmp/hermes-warmup hermes config get personalities.warmup --json \
    && rm -rf /tmp/hermes-warmup

WORKDIR /repo
