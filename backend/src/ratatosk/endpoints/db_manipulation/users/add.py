from fastapi import HTTPException

from ratatosk.core.policies import validate_policy_rules
from ratatosk.core.security import PH
from ratatosk.db.models import AccessPolicy, User
from ratatosk.db.session import async_session_maker

from .models import UserContent, UserCreate


async def add_new_user(data: UserCreate) -> UserContent:
    async with async_session_maker() as session:
        dump = data.model_dump(exclude={"password"})
        if data.password:
            dump["hashed_password"] = PH.hash(data.password)

        if dump.get("policy_id"):
            pol = await session.get(AccessPolicy, dump["policy_id"])
            if pol is None:
                raise HTTPException(
                    status_code=404, detail="Access policy not found."
                )

        if dump.get("policy_overrides") is not None:
            try:
                validated = validate_policy_rules(
                    dump["policy_overrides"], prune_defaults=False
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            dump["policy_overrides"] = validated or None

        user = User(**dump)
        session.add(user)
        await session.commit()
        await session.refresh(user)

        return UserContent.model_validate(user)
