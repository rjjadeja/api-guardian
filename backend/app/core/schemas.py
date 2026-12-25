"""Building blocks shared by the request and response models."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)


class Role(StrEnum):
    ADMIN = "ADMIN"
    ANALYST = "ANALYST"
    VIEWER = "VIEWER"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        return _SEVERITIES.index(self)

    def raised(self) -> Severity:
        return _SEVERITIES[min(self.rank + 1, len(_SEVERITIES) - 1)]


_SEVERITIES = tuple(Severity)

HttpMethod = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
Environment = Literal["production", "staging", "development"]
TextSource = Literal["LLM", "TEMPLATE"]


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain null characters")
    return value


SafeText = Annotated[str, AfterValidator(_no_nul)]
Name = Annotated[SafeText, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Email = Annotated[
    SafeText,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
NewPassword = Annotated[SecretStr, Field(min_length=10, max_length=128)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PartialInput(Input):
    """A change request that must name at least one field and cannot set a field to null."""

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} must not be null")
        return self


class SubjectOut(BaseModel):
    kind: Literal["SERVICE", "ENDPOINT", "CLIENT", "IP"]
    key: str
    endpoint_id: int | None
    label: str


class EndpointRef(BaseModel):
    endpoint_id: int
    method: HttpMethod
    route: str
