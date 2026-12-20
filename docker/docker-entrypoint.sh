#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# First start: /etc/dvbtx/dvbtx.toml is created from the model; afterwards it is read as it is.
set -e
mkdir -p /run/dvbtx
if [ ! -f /etc/dvbtx/dvbtx.toml ]; then
    cp /usr/share/dvbtx/dvbtx.toml.default /etc/dvbtx/dvbtx.toml
    # editable on the host without sudo: owned like the mounted folder, or by PUID:PGID when the
    # folder belongs to root (created by the daemon), and then the folder too (editors write beside)
    if [ "$(stat -c %u /etc/dvbtx)" = 0 ]; then
        chown "${PUID:-1000}:${PGID:-1000}" /etc/dvbtx /etc/dvbtx/dvbtx.toml
    else
        chown --reference=/etc/dvbtx /etc/dvbtx/dvbtx.toml
    fi
    echo "dvbtx: /etc/dvbtx/dvbtx.toml created from the default model (null radio), edit it and restart" >&2
fi
# dvbtx replaces this shell under tini, which hands it the SIGTERM of "docker stop"
exec "$@"
