from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from deerflow_extension_api import ExtensionRegistry, extension


@extension(api="0.2.14", name="happain-thesis-creator")
def install(registry: ExtensionRegistry, config: Mapping[str, Any]) -> None:
    from .claude import Claude
    from .http import build_router
    from .postgres import Postgres
    from .providers import Design, Gitee
    from .workflow import ThesisWorkflow

    directory = os.environ.get("HAPPAIN_THESIS_DATA_DIR") or config.get("data_dir")
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        raise ValueError("Set HAPPAIN_THESIS_DATA_DIR to an absolute local path")
    root = Path(directory).resolve()
    service = ThesisWorkflow(root, Gitee(), Design(), Postgres(root / "credentials"), Claude())
    registry.service(service)
    registry.routers((build_router(service),))
