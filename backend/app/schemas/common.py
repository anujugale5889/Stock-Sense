"""Shared base schema, structured error payload, and pagination/metadata models."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

RiskTier = Literal["Critical", "High", "Medium", "Low"]


class StrictSchema(BaseModel):
    """Base schema enforcing ORM attribute mapping and forbidding unexpected keys."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class ErrorResponse(StrictSchema):
    """Structured API error envelope returned for validation and domain errors."""

    code: str
    message: str
    detail: str | None = None
