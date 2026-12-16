"""Verify Supabase access tokens (ES256 via JWKS) independently of Next.js."""
from __future__ import annotations
import jwt
from jwt import PyJWKClient
from investigator.core.config import supabase_url

_client: PyJWKClient | None = None


class AuthError(Exception): ...


def _jwks() -> PyJWKClient:
    global _client
    if _client is None:
        _client = PyJWKClient(f"{supabase_url()}/auth/v1/.well-known/jwks.json", cache_keys=True, lifespan=3600)
    return _client


def verify_token(token: str) -> dict:
    try:
        key = _jwks().get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["ES256", "RS256"], audience="authenticated", options={"require": ["exp", "sub"]})
    except Exception as e:
        raise AuthError(str(e)) from e
    return claims
