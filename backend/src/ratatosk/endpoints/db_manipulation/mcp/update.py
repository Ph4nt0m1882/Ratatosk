from fastapi import HTTPException

from ratatosk.core.policies import resolve_user_policy
from ratatosk.db.models import MCPServer, User
from ratatosk.db.session import async_session_maker

from .add import to_mcp_server_data
from .models import MCPServerData, MCPServerUpdate


async def update_mcp_server(
    server_id: str, data: MCPServerUpdate, user: User
) -> MCPServerData:
    clean_update = data.model_dump(exclude_none=True)

    policy = await resolve_user_policy(user)
    if not policy.get("tools.use_mcp"):
        raise HTTPException(
            status_code=403,
            detail="MCP tools & servers are disabled by your access policy.",
        )

    async with async_session_maker() as session:
        server = await session.get(MCPServer, server_id)
        if server is None:
            raise HTTPException(status_code=404, detail="MCP server not found")

        if server.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions")

        next_transport = clean_update.get("transport", server.transport)
        next_tr_str = (
            next_transport.value
            if hasattr(next_transport, "value")
            else str(next_transport)
        )
        if next_tr_str.lower().strip() == "stdio" and not policy.get(
            "tools.use_mcp_stdio"
        ):
            raise HTTPException(
                status_code=403,
                detail="Local stdio MCP servers are disabled by your access policy.",
            )

        for key, value in clean_update.items():
            if key == "transport" and hasattr(value, "value"):
                setattr(server, key, value.value)
            else:
                setattr(server, key, value)

        await session.commit()
        await session.refresh(server)
        return to_mcp_server_data(server)
