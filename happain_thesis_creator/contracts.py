from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

REPOSITORY = re.compile(r"https://gitee\.com/(?P<owner>[A-Za-z0-9_-]+)/(?P<name>[A-Za-z0-9_.-]+?)(?:\.git)?/?\Z")
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
BUSY = frozenset({"queued", "analyzing", "designing", "developing"})


class ThesisError(Exception):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


def relative_file(value: str) -> str:
    parts = value.split("/")
    if (
        not value
        or len(value) > 300
        or "\\" in value
        or ":" in value
        or "\x00" in value
        or any(part in {"", ".", ".."} or part.startswith(".") or PureWindowsPath(part).is_reserved() for part in parts)
        or PurePosixPath(value).is_absolute()
    ):
        raise ValueError("expected a repository-relative file path")
    return value


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TemplateInput(Payload):
    name: str = Field(min_length=1, max_length=100)
    repository: str = Field(max_length=300)
    branch: str = Field(default="main", min_length=1, max_length=120)
    postgres_version: str = Field(pattern=r"^[1-9][0-9](\.[0-9]+)?$")
    baseline_scripts: list[str] = Field(min_length=1, max_length=40)
    config_files: list[str] = Field(min_length=1, max_length=20)
    build_commands: list[list[str]] = Field(min_length=1, max_length=10)
    test_commands: list[list[str]] = Field(min_length=1, max_length=10)
    enabled: bool = False

    @field_validator("repository")
    @classmethod
    def validate_repository(cls, value: str) -> str:
        match = REPOSITORY.fullmatch(value)
        if not match or match["name"] in {".", ".."} or match["name"].startswith("."):
            raise ValueError("expected an HTTPS Gitee repository URL")
        return f"https://gitee.com/{match['owner']}/{match['name']}"

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, value: str) -> str:
        if (
            not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", value)
            or ".." in value
            or any(not part or part.startswith(".") or part.endswith((".", ".lock")) for part in value.split("/"))
        ):
            raise ValueError("expected a Git branch name")
        return value

    @field_validator("baseline_scripts", "config_files")
    @classmethod
    def validate_files(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(value.casefold() for value in values)):
            raise ValueError("duplicate file")
        return [relative_file(value) for value in values]

    @field_validator("build_commands", "test_commands")
    @classmethod
    def validate_commands(cls, values: list[list[str]]) -> list[list[str]]:
        for command in values:
            if not 1 <= len(command) <= 24 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", command[0]):
                raise ValueError("commands must be argv arrays beginning with an executable name")
            if any(not argument or len(argument) > 512 or any(char in argument for char in "\r\n\x00") for argument in command):
                raise ValueError("invalid command argument")
        return values


class ProjectInput(Payload):
    template_id: UUID
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=8000)
    repository_path: str = Field(pattern=SLUG)
    request_id: UUID


class DecisionInput(Payload):
    action: Literal["approve_plan", "revise_plan", "approve_prototype", "revise_prototype", "retry", "clarify"]
    request_id: UUID
    revision: int = Field(ge=0)
    feedback: str = Field(default="", max_length=8000)
