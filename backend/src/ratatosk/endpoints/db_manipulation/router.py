from fastapi import APIRouter, Depends

from ratatosk.core.security import get_current_user

from .agents.router import router as agents_router
from .attachments.router import router as attachments_router
from .commands.router import router as commands_router
from .conversations.router import router as conversation_router
from .documents.router import router as documents_router
from .hooks.router import router as hooks_router
from .mcp.router import router as mcp_router
from .persona.router import router as persona_router
from .policies.router import router as policies_router
from .preferences.router import router as preferences_router
from .rules.router import router as rules_router
from .skills.router import router as skills_router
from .system_prompts.router import router as system_prompts_router
from .usage.router import router as usage_router
from .users.router import router as users_router

router = APIRouter(
    prefix="/db",
    tags=["Database manipulation"],
    dependencies=[Depends(get_current_user)],
)

router.include_router(agents_router)
router.include_router(attachments_router)
router.include_router(commands_router)
router.include_router(conversation_router)
router.include_router(documents_router)
router.include_router(hooks_router)
router.include_router(mcp_router)
router.include_router(persona_router)
router.include_router(policies_router)
router.include_router(preferences_router)
router.include_router(rules_router)
router.include_router(skills_router)
router.include_router(system_prompts_router)
router.include_router(usage_router)
router.include_router(users_router)
