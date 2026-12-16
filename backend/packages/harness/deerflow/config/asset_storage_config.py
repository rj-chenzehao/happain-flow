"""Operator settings for the private R2 asset library."""

import re

from pydantic import BaseModel, ConfigDict, model_validator


class AssetStorageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    enabled: bool = False
    bucket: str = ""
    prefix: str = "happain-flow/assets/"
    region: str = "auto"
    endpoint: str = ""

    @model_validator(mode="after")
    def validate_r2_destination(self):
        if self.enabled:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", self.bucket):
                raise ValueError("assets.bucket must be an R2 bucket name")
            if not re.fullmatch(r"https://[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com", self.endpoint):
                raise ValueError("assets.endpoint must be an official R2 S3 endpoint")
            if not re.fullmatch(r"(?:[a-zA-Z0-9_-]+/)+", self.prefix):
                raise ValueError("assets.prefix must be a relative object prefix ending in /")
            if self.region != "auto":
                raise ValueError("assets.region must be auto")
        return self
