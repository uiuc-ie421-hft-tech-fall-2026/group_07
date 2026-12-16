#!/bin/bash
# Generate an auth.conf line without putting the password in argv.
# Usage: bash scripts/gen_password.sh [--stdin] [username [role]]
# Default: prompt twice for the admin password. --stdin reads one password line.
set -euo pipefail

FROM_STDIN=0
if [[ "${1:-}" == --stdin ]]; then
  FROM_STDIN=1
  shift
fi
if [[ $# -gt 2 ]]; then
  echo "Usage: $0 [--stdin] [username [role]]" >&2
  exit 1
fi
USER_NAME="${1:-admin}"
ROLE="${2:-admin}"
if [[ ! "$USER_NAME" =~ ^[a-zA-Z0-9_.-]+$ ]] || [[ "$ROLE" != admin && "$ROLE" != operator && "$ROLE" != viewer ]]; then
  echo "Use a username containing letters, digits, _, ., or - and role admin, operator, or viewer." >&2
  exit 1
fi
if ! command -v argon2 >/dev/null || ! command -v openssl >/dev/null; then
  echo "Install argon2 and openssl before generating a password hash." >&2
  exit 1
fi

PASSWORD=""
if [[ "$FROM_STDIN" == 1 ]]; then
  IFS= read -r PASSWORD || [[ -n "$PASSWORD" ]]
else
  if [[ ! -t 0 ]]; then
    echo "Interactive password setup needs a terminal. Provision /etc/kvm/auth.conf with --stdin first." >&2
    exit 1
  fi
  read -r -s -p "Password for $USER_NAME: " PASSWORD
  printf '\n' >&2
  read -r -s -p "Confirm password: " CONFIRM
  printf '\n' >&2
  if [[ "$PASSWORD" != "$CONFIRM" ]]; then
    echo "Passwords do not match." >&2
    exit 1
  fi
  unset CONFIRM
fi
if [[ -z "$PASSWORD" ]]; then
  echo "The password cannot be empty." >&2
  exit 1
fi

HASH="$(printf '%s' "$PASSWORD" | argon2 "$(openssl rand -base64 16)" -id -e -t 3 -m 16 -p 4)"
unset PASSWORD
printf '%s:%s:%s\n' "$USER_NAME" "$HASH" "$ROLE"
