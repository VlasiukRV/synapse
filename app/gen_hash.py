"""Print the hash of a password for secret_hash in an auth_check flow step.

Usage: python -m app.gen_hash

The hash depends on TOKEN_SECRET_KEY, so run it with the same .env as the server.
"""
import sys
from getpass import getpass

from dotenv import load_dotenv

from app.core.auth import hash_password

load_dotenv()

if __name__ == "__main__":
    password = getpass("Password: ")
    if not password:
        sys.exit("The password must not be empty")
    if getpass("Repeat password: ") != password:
        sys.exit("The passwords do not match")
    print(hash_password(password))
