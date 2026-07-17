from __future__ import annotations

import hmac
import os
from typing import Optional

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from core.config import settings

API_KEY_HEADER = "Authorization"
api_key_header = APIKeyHeader(name=API_KEY_HEADER, auto_error=False)


def _configured_api_key() -> Optional[str]:
    return os.getenv("IDP_API_KEY") or settings.idp_api_key


def _extract_token(header_value: Optional[str], request: Optional[Request]) -> Optional[str]:
    """Accept either `Authorization: Bearer <token>` or a `?api_key=<token>` query param.

    The query-param form is for streaming clients (e.g., EventSource) that
    cannot set custom headers; the Bearer header is preferred everywhere else.
    """
    if header_value:
        scheme, _, token = header_value.partition(" ")
        if scheme and scheme.lower() == "bearer" and token:
            return token
        return None
    if request is not None:
        return request.query_params.get("api_key") or None
    return None


async def get_api_key(
    request: Request,
    api_key_header_value: Optional[str] = Security(api_key_header),
) -> object:
    """Validate the request's API key.

    If IDP_API_KEY is not configured, run in open mode (development).
    Otherwise require a valid Bearer token or `?api_key=` query parameter.
    """
    api_key = _configured_api_key()
    if not api_key:
        return True

    token = _extract_token(api_key_header_value, request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing_credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not hmac.compare_digest(token, api_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="invalid_api_key",
        )
    return token
