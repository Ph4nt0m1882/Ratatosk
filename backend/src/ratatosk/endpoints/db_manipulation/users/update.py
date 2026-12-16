from fastapi import HTTPException, Response
from sqlalchemy import select

from ratatosk.core.policies import validate_policy_rules
from ratatosk.core.security import PH
from ratatosk.db.models import AccessPolicy, User
from ratatosk.db.session import async_session_maker

from .models import UserContent, UserUpdate


async def update_user(
    id: str,
    current_user: User,
    data: UserUpdate,
    response: Response,
) -> UserContent:
    clean_update = data.model_dump(exclude_unset=True)

    async with async_session_maker() as session:
        stmt = select(User).where(User.id == id)
        user = (await session.execute(stmt)).scalar_one_or_none()

        if user is None:
            raise HTTPException(status_code=404, detail="User not found")

        notices: list[str] = []
        if not current_user.is_admin:
            restricted = {"is_active", "is_admin", "policy_id", "policy_overrides"}
            stripped = [k for k in restricted if k in clean_update]
            if stripped:
                for k in stripped:
                    clean_update.pop(k, None)
                notices.append(
                    "Administrator privileges required to modify role/policy fields; ignored"
                )
        elif user.id == current_user.id and (
            "is_active" in clean_update or "is_admin" in clean_update
        ):
            notices.append(
                "Cannot modify is_active or is_admin on your own account; ignored"
            )
            clean_update.pop("is_active", None)
            clean_update.pop("is_admin", None)

        if notices:
            response.headers["X-Server-Notice"] = "; ".join(notices)

        if "policy_id" in clean_update and clean_update["policy_id"]:
            pol = await session.get(AccessPolicy, clean_update["policy_id"])
            if pol is None:
                raise HTTPException(
                    status_code=404, detail="Access policy not found."
                )

        if "policy_overrides" in clean_update:
            raw_ov = clean_update["policy_overrides"]
            if raw_ov is None:
                clean_update["policy_overrides"] = None
            else:
                try:
                    validated = validate_policy_rules(raw_ov, prune_defaults=False)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                clean_update["policy_overrides"] = validated or None

        for key, value in clean_update.items():
            if key == "password":
                if not value:
                    continue
                key, value = "hashed_password", PH.hash(value)
            setattr(user, key, value)

        await session.commit()
        await session.refresh(user)

    return UserContent.model_validate(user)
