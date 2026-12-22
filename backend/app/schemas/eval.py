from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

# The four diet values also defined as a DB CHECK constraint in the User model.
DietLiteral = Literal["veg", "jain", "eggetarian", "nonveg"]


class EvalTokenRequest(BaseModel):
    diet: DietLiteral
    allergens: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    city: Annotated[str, Field(min_length=1)]
    budget: Annotated[int, Field(gt=0)]

    @field_validator("city")
    @classmethod
    def city_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("city must not be blank")
        return v.strip()


class EvalTokenResponse(BaseModel):
    token: str
