from datetime import datetime

from pydantic import BaseModel, Field


class PersonaFacetData(BaseModel):
    id: str
    user_id: str
    title: str
    items: list[str]
    is_core: bool
    has_embedding: bool
    embedding_model: str | None = None
    created_at: datetime
    updated_at: datetime


class PersonaFacetCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    items: list[str] = Field(..., min_length=1)
    is_core: bool = False


class PersonaFacetUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    items: list[str] | None = None
    is_core: bool | None = None
