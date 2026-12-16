"""Administrator access to the local asset library and creator tools."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.gateway.auth.models import User
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.deps import get_current_user_from_request


def is_active_admin(user: User | None) -> bool:
    return user is not None and user.system_role == "admin" and not user.disabled and not user.needs_setup


async def asset_owner(request: Request) -> str:
    user = await get_current_user_from_request(request)
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION or not is_active_admin(user):
        raise HTTPException(403, "assets_access_denied")
    return str(user.id)


AssetOwner = Annotated[str, Depends(asset_owner)]
