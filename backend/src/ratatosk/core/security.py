import base64
import hashlib
from typing import Annotated

from argon2 import PasswordHasher
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import dynamic_settings
from ratatosk.db.models import User

PH = PasswordHasher()
FERNET = Fernet(
    base64.urlsafe_b64encode(hashlib.sha256(settings.secret_key.encode()).digest())
)
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


_ENC_PREFIX = "enc:v1:"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def encrypt_secret(value: str) -> str:
    """Encrypt a secret string at rest with Ratatosk's Fernet key (idempotent)."""
    if not value or value.startswith(_ENC_PREFIX):
        return value
    return f"{_ENC_PREFIX}{FERNET.encrypt(value.encode('utf-8')).decode('ascii')}"


def decrypt_secret(value: str) -> str:
    """Decrypt a Fernet-encrypted secret (transparently passes through legacy plaintext)."""
    if not value or not value.startswith(_ENC_PREFIX):
        return value
    token = value.removeprefix(_ENC_PREFIX).encode("ascii")
    try:
        return FERNET.decrypt(token).decode("utf-8")
    except InvalidToken:
        return value


def encrypt_credentials_dict(creds: dict | None) -> dict[str, str]:
    if not creds:
        return {}
    return {
        str(k): encrypt_secret(str(v))
        for k, v in creds.items()
        if v not in (None, "")
    }


def decrypt_credentials_dict(creds: dict | None) -> dict[str, str]:
    if not creds:
        return {}
    return {
        str(k): decrypt_secret(str(v))
        for k, v in creds.items()
        if v not in (None, "")
    }


def create_access_token(user_id: str) -> str:
    return FERNET.encrypt(user_id.encode()).decode()


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
) -> User:
    try:
        user_id = FERNET.decrypt(
            token.encode(),
            ttl=dynamic_settings.access_token_expire_minutes * 60,
        ).decode()
    except InvalidToken:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    user = await User.get_by_id(user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Inactive or non-existent user",
        )
    return user


async def get_current_admin(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required",
        )
    return current_user


def ensure_owner_or_admin(
    owner_user_id: str | None,
    user: User,
    *,
    resource: str = "resource",
    global_admin_only: bool = True,
) -> None:
    """Enforce global=admin-only (when requested) and private=owner-or-admin access."""
    if owner_user_id is None:
        if global_admin_only and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail=f"Only administrators can manage global {resource}.",
            )
    elif owner_user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")


def resolve_list_target_user(
    user: User, *, all_users: bool = False, user_id: str | None = None
) -> str | None:
    """Resolve target user_id for list endpoints (`None` means unrestricted admin all-users)."""
    if all_users:
        if not user.is_admin:
            raise HTTPException(
                status_code=403, detail="Administrator privileges required."
            )
        return None
    if user_id and user_id != user.id:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions.")
        return user_id
    return user.id


def translate_domain_error(
    exc: Exception, *, default_status: int = 502
) -> HTTPException:
    """Map standard Python domain exceptions to consistent FastAPI HTTP status codes."""
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, (LookupError, FileNotFoundError)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, FileExistsError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=default_status, detail=str(exc))
