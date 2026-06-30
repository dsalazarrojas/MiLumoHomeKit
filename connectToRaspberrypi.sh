#!/bin/bash

# Helper script to SSH into the Raspberry Pi using predefined environment variables.
# Requires the following environment variables to be set (e.g., in ~/.zshrc):
#   RASPBERRY_USER
#   RASPBERRY_HOST
#   RASPBERRY_PASSWORD

set -e

missing_vars=()
[[ -z "$RASPBERRY_USER" ]] && missing_vars+=("RASPBERRY_USER")
[[ -z "$RASPBERRY_HOST" ]] && missing_vars+=("RASPBERRY_HOST")
[[ -z "$RASPBERRY_PASSWORD" ]] && missing_vars+=("RASPBERRY_PASSWORD")

if [[ ${#missing_vars[@]} -gt 0 ]]; then
    echo "Error: missing required environment variables: ${missing_vars[*]}" >&2
    echo "Ensure they are exported (e.g., in ~/.zshrc) before running this script." >&2
    exit 1
fi

if ! command -v sshpass >/dev/null 2>&1; then
    echo "Error: sshpass is required but not installed. Install with 'brew install hudochenkov/sshpass/sshpass'." >&2
    exit 1
fi

# Allow additional SSH arguments via $@
sshpass -p "$RASPBERRY_PASSWORD" ssh -o StrictHostKeyChecking=no "$RASPBERRY_USER@$RASPBERRY_HOST" "$@"
