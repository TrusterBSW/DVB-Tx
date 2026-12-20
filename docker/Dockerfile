# SPDX-License-Identifier: GPL-3.0-or-later
# dvbtx in a container, for driving edgeQAM boards over the network.
# Built from the repository root (the .deb comes from releases/):
#   docker build --network host -f docker/Dockerfile -t dvbtx .
# or: docker compose -f docker/compose.yaml up -d --build
# (--network host: apt reaches the mirrors even on a daemon running with "iptables": false)
FROM debian:trixie-slim

# the package named in releases/LATEST (the last published version); ca-certificates: the HTTPS sources
# and guides (only recommended by the libraries, and the install leaves out the recommended packages)
COPY releases/ /tmp/releases/
RUN set -eu; \
    export DEBIAN_FRONTEND=noninteractive; \
    deb="/tmp/releases/$(cat /tmp/releases/LATEST)"; \
    apt-get update --error-on=any; \
    apt-get install -y --no-install-recommends "$deb" tini ca-certificates; \
    rm -rf /var/lib/apt/lists/* /tmp/releases

# the configuration the package installs, kept as the model of a first start:
# - the web page open on every interface (127.0.0.1 is not reachable from outside a container)
# - the null radio: a first start transmits nothing (the image has no SDR library, and an edgeqam
#   radio needs its boards' addresses: /usr/share/dvbtx/configs/edgeqam-4mux.toml)
# the build stops if a line was not found
RUN set -eu; \
    sed -e 's/^listen = "127\.0\.0\.1:8080"/listen = "0.0.0.0:8080"/' \
        -e 's/^driver = "hackrf"  /driver = "null"    /' \
        /etc/dvbtx/dvbtx.toml > /usr/share/dvbtx/dvbtx.toml.default; \
    grep -q '^listen = "0\.0\.0\.0:8080"' /usr/share/dvbtx/dvbtx.toml.default; \
    grep -q '^driver = "null" ' /usr/share/dvbtx/dvbtx.toml.default; \
    ! grep -q '^driver = "hackrf"' /usr/share/dvbtx/dvbtx.toml.default

COPY docker/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod 755 /usr/local/bin/docker-entrypoint.sh

# PUID/PGID: owner given to the configuration created at the first start when the mounted folder
# belongs to root (the daemon creates a missing bind mount folder as root)
ENV HOME=/root PYTHONUNBUFFERED=1 PUID=1000 PGID=1000
WORKDIR /root
EXPOSE 8080/tcp
# tini is PID 1, not dvbtx: the engine stops at once when its parent is PID 1 (it takes it for an orphan,
# so as never to keep transmitting without its supervisor); tini also forwards the signals and reaps
# the zombies of ffmpeg
ENTRYPOINT ["/usr/bin/tini", "--", "docker-entrypoint.sh"]
CMD ["dvbtx", "run", "--config", "/etc/dvbtx/dvbtx.toml"]
