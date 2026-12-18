# Local-only fallback for lifecycle tests without a host herdr.
# Install the terminal runtime using its official installer documented at
# https://herdr.dev/tui/docs/install/; never publish this image.
FROM docker.io/library/ubuntu:24.04
RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates curl python3 bash \
    && curl --fail --silent --show-error --location https://herdr.dev/install.sh --output /install-herdr.sh \
    && sh /install-herdr.sh \
    && cp /root/.local/bin/herdr /usr/local/bin/herdr \
    && rm /install-herdr.sh \
    && rm -rf /var/lib/apt/lists/*
ENV TERM=xterm-256color
