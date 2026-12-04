from datetime import date
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field, model_validator

from app.core.recipe_sources import RECIPE_ID_PATTERN
from app.schemas.catalog import ContractModel
from app.schemas.common import SuccessResponse


def _iso_date(value: str) -> date:
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError("Use YYYY-MM-DD")
    return parsed


PlanDate = Annotated[date, BeforeValidator(_iso_date)]


class MealSlot(StrEnum):
    breakfast = "breakfast"
    lunch = "lunch"
    dinner = "dinner"
    snack = "snack"
    special = "special"


class MealPlanSave(ContractModel):
    recipe_id: str = Field(pattern=RECIPE_ID_PATTERN, max_length=64)
    recipe_revision_id: UUID | None = None


DailyMealSlot = Literal["breakfast", "lunch", "dinner"]


class DailyMealChoice(ContractModel):
    meal_slot: DailyMealSlot
    recipe_id: str = Field(pattern=RECIPE_ID_PATTERN, max_length=64)
    recipe_revision_id: UUID


class ExpectedDailyMeal(ContractModel):
    meal_slot: DailyMealSlot
    recipe_revision_id: UUID


class DailyMealPlanSave(ContractModel):
    items: list[DailyMealChoice] = Field(max_length=3)
    expected_items: list[ExpectedDailyMeal] = Field(max_length=3)

    @model_validator(mode="after")
    def unique_slots(self):
        for items in (self.items, self.expected_items):
            if len({item.meal_slot for item in items}) != len(items):
                raise ValueError("Each meal slot must appear once")
        return self


class PlannedMeal(ContractModel):
    meal_slot: MealSlot
    recipe_id: str
    recipe_revision_id: UUID
    name: str
    is_active: bool


class DayMealPlan(ContractModel):
    plan_date: date
    items: list[PlannedMeal]


MealPlanResponse = SuccessResponse[DayMealPlan]
PlannedMealResponse = SuccessResponse[PlannedMeal]
