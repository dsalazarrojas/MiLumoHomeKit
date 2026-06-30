#!/usr/bin/env python3
"""Generate a werkzeug password hash for MILUMO_OAUTH_PASSWORD_HASH."""

import argparse
import getpass

from werkzeug.security import generate_password_hash


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate an OAuth password hash for MiLumoHomeKit.")
    parser.add_argument("--password", help="Password to hash. If omitted, prompt securely.")
    args = parser.parse_args()

    password = args.password or getpass.getpass("OAuth password: ")
    confirm = args.password or getpass.getpass("Confirm password: ")
    if password != confirm:
        raise SystemExit("Passwords do not match.")

    print(generate_password_hash(password))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
