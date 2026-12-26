# app/core/auth.py
import os
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader
from jose import jwt, JWTError

ALGORITHM = "HS256"
logger = logging.getLogger("uvicorn.error")

def get_secret_key():
    key = os.getenv("TOKEN_SECRET_KEY")
    if not key:
        raise RuntimeError("TOKEN_SECRET_KEY is missing in env")
    return key

def hash_password(password: str) -> str:
    salt = get_secret_key()
    return hashlib.sha256((password + salt).encode()).hexdigest()

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return hash_password(plain_password) == hashed_password

def create_access_token(data: dict, expires_delta: timedelta = timedelta(hours=24)):
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(hours=24)

    to_encode.update({"exp": expire})

    try:
        encoded_jwt = jwt.encode(to_encode, get_secret_key(), algorithm=ALGORITHM)
        return encoded_jwt
    except Exception as e:
        logger.error(f"Failed to encode JWT: {e}")
        raise RuntimeError("Token generation failed")

def decode_access_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, get_secret_key(), algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return {}

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

def require_api_key(env_name: str):
    """Build a dependency that allows a request only if X-API-Key matches the given env variable.

    Fails closed when the variable is not set.
    """
    def check(api_key: str | None = Security(api_key_header)) -> None:
        expected = os.getenv(env_name)
        if not expected:
            logger.error(f"{env_name} is missing in env, rejecting request")
            raise HTTPException(status_code=503, detail="This API is not configured")

        if not api_key or not secrets.compare_digest(api_key.encode(), expected.encode()):
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    return check

require_admin_api_key = require_api_key("ADMIN_API_KEY")
require_builder_api_key = require_api_key("BUILDER_API_KEY")
