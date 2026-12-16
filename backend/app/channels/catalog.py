"""Declarations for built-in channels, readable without loading platform SDKs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ChannelCredentialField:
    name: str
    label: str
    secret: bool = False
    transport_required: bool = True
    counts_as_credential: bool = True


@dataclass(frozen=True, slots=True)
class ChannelDefinition:
    display_name: str
    adapter: str
    bind_mode: Literal["binding_code", "deep_link"] | None = "binding_code"
    setup_mode: Literal["credentials", "wechat_qr"] = "credentials"
    uses_transport_lease: bool = True
    credential_fields: tuple[ChannelCredentialField, ...] = ()
    supports_streaming: bool = False
    proactive_notifications: bool = False
    proactive_group_notifications: bool = False


# Settings follows this order. Workers resolve adapter paths only when starting
# a channel. A recorded capability says what a transport supports when running.
CHANNEL_DEFINITIONS: dict[str, ChannelDefinition] = {
    "feishu": ChannelDefinition(
        "Feishu",
        "app.channels.feishu:FeishuChannel",
        credential_fields=(
            ChannelCredentialField("app_id", "App ID"),
            ChannelCredentialField("app_secret", "App secret", secret=True),
        ),
        supports_streaming=True,
        proactive_notifications=True,
        proactive_group_notifications=True,
    ),
    "wechat": ChannelDefinition(
        "WeChat",
        "app.channels.wechat:WechatChannel",
        setup_mode="wechat_qr",
        credential_fields=(ChannelCredentialField("bot_token", "Bot token", secret=True),),
        proactive_notifications=True,
    ),
    "wecom": ChannelDefinition(
        "WeCom",
        "app.channels.wecom:WeComChannel",
        credential_fields=(
            ChannelCredentialField("bot_id", "Bot ID"),
            ChannelCredentialField("bot_secret", "Bot secret", secret=True),
        ),
        supports_streaming=True,
        proactive_notifications=True,
        proactive_group_notifications=True,
    ),
    "qq": ChannelDefinition(
        "QQ",
        "app.channels.qq:QQChannel",
        credential_fields=(
            ChannelCredentialField("app_id", "App ID"),
            ChannelCredentialField("client_secret", "Client secret", secret=True),
        ),
        proactive_notifications=True,
        proactive_group_notifications=True,
    ),
}


def get_channel_definition(provider: object) -> ChannelDefinition | None:
    return CHANNEL_DEFINITIONS.get(provider) if isinstance(provider, str) else None
