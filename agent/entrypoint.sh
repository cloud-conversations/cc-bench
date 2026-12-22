#!/bin/sh
set -eu
# Start a trial's empty Claude config folder from the one CC_BENCH_CLAUDE_CONFIG names.
if [ -z "$(ls -A "$CLAUDE_CONFIG_DIR")" ]; then
  cp -R "/opt/claude/$CC_BENCH_CLAUDE_CONFIG/." "$CLAUDE_CONFIG_DIR/"
fi
exec "$@"
