"""Typed handoff contracts for catalog APIs; these do not register routes."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from app.core.recipe_sources import RECIPE_ID_PATTERN
from app.schemas.common import SuccessResponse


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Allergen = Literal[
    "알류",
    "우유",
    "메밀",
    "땅콩",
    "대두",
    "밀",
    "고등어",
    "게",
    "새우",
    "돼지고기",
    "복숭아",
    "토마토",
    "아황산류",
    "호두",
    "닭고기",
    "쇠고기",
    "오징어",
    "조개류",
    "잣",
]


class PageQuery(ContractModel):
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10000)
    q: str | None = Field(default=None, min_length=1, max_length=100)


class RecipeListQuery(PageQuery):
    category: str | None = Field(default=None, min_length=1, max_length=50)
    cooking_method: str | None = Field(default=None, min_length=1, max_length=50)
    exclude_allergens: list[Allergen] = Field(default_factory=list, max_length=19)
    meal_group: (
        Literal["rice", "soup", "noodles", "protein", "side", "dessert"] | None
    ) = None
    meal_time: Literal["breakfast", "lunch", "dinner", "snack"] | None = None


IngredientPreference = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class RecipeRecommendationRequest(ContractModel):
    meal_time: Literal["breakfast", "lunch", "dinner", "snack"]
    health_conditions: list[Literal["hypertension", "diabetes"]] = Field(
        default_factory=list, max_length=2
    )
    soft_food: bool = False
    simple_cooking: bool = False
    preferred_ingredients: list[IngredientPreference] = Field(
        default_factory=list, max_length=30
    )
    exclude_allergens: list[Allergen] = Field(default_factory=list, max_length=19)
    exclude_ingredients: list[IngredientPreference] = Field(
        default_factory=list, max_length=30
    )
    limit: int = Field(default=5, ge=1, le=20)


class RecipeImages(ContractModel):
    small: str | None
    large: str | None


class RecipeIngredient(ContractModel):
    order_no: int = Field(ge=1)
    section: str | None
    name: str
    name_raw: str
    amount_text: str | None
    amount: float | None
    unit: str | None
    amount_kind: Literal["measured", "qualitative", "none"]


class RecipeStep(ContractModel):
    no: int = Field(ge=1, le=20)
    text: str
    image: str | None
    source_field: str


class RecipeNutrition(ContractModel):
    basis: Literal["per_serving_unverified"]
    serving_weight_g: float | None
    ingredient_servings: float | None
    energy_kcal: float | None
    carbohydrate_g: float | None
    protein_g: float | None
    fat_g: float | None
    sodium_mg: float | None
    energy_from_macros_kcal: float | None
    energy_ratio: float | None
    suspect: bool


NutrientKey = Literal[
    "energy_kcal",
    "carbohydrate_g",
    "protein_g",
    "fat_g",
    "sodium_mg",
    "sugars_g",
    "fiber_g",
    "sat_fat_g",
    "cholesterol_mg",
    "potassium_mg",
    "calcium_mg",
]


class NutrientAmounts(ContractModel):
    # The five nutrients the app shows come first; foods have no empty values for them.
    energy_kcal: float | None
    carbohydrate_g: float | None
    protein_g: float | None
    fat_g: float | None
    sodium_mg: float | None
    sugars_g: float | None
    fiber_g: float | None
    sat_fat_g: float | None
    cholesterol_mg: float | None
    potassium_mg: float | None
    calcium_mg: float | None


class NutrientDensity(ContractModel):
    # Portion-free values for comparing recipes; null unless every ingredient was computed.
    sodium_mg_per_1000kcal: float | None
    carbohydrate_energy_pct: float | None
    protein_energy_pct: float | None
    fat_energy_pct: float | None


class NutritionNotice(ContractModel):
    code: Literal[
        "partial",
        "qualitative_not_counted",
        "amount_unknown",
        "estimated_amount",
        "filled_value",
    ]
    label: str
    items: list[dict[str, JsonValue]]


class ComputedNutrition(ContractModel):
    """Ingredient-based nutrition (food_nutrition_contract.md 3.4), separate from `nutrition`."""

    basis: Literal["whole_recipe"]
    servings: float | None
    total: NutrientAmounts
    # Only when the ingredient text states 'N인분'; a serving is never made up.
    per_serving: NutrientAmounts | None
    partial_nutrients: list[NutrientKey]
    complete: bool
    density: NutrientDensity
    notices: list[NutritionNotice]
    version: str | None


class AllergenEvidence(ContractModel):
    ingredient: str
    term: str
    kind: Literal["direct", "usually"]
    from_: str | None = Field(default=None, alias="from")


class DetectedAllergen(ContractModel):
    allergen: Allergen
    kind: Literal["direct", "usually"]
    evidence: list[AllergenEvidence]


class UncertainAllergen(ContractModel):
    ingredient: str
    term: str
    candidates: list[Allergen]


class RecipeAllergens(ContractModel):
    basis: Literal["ingredient_name"]
    detected: list[DetectedAllergen]
    needs_check: list[UncertainAllergen]
    not_determinable: list[Allergen]
    complete: bool


class QualityIssue(ContractModel):
    code: str
    severity: Literal["warning", "error"]
    label: str
    detail: dict[str, JsonValue]


class RecipeQuality(ContractModel):
    status: Literal["ok", "flagged", "hold"]
    issues: list[QualityIssue]
    info_codes: list[str]
    missing_fields: list[str]


class RecipeSource(ContractModel):
    provider: str | None
    service: Literal["COOKRCP01", "EPIS_RECIPE"]
    source_id: str
    fetched_at: AwareDatetime | None
    raw_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    revision_id: UUID | None = None


class RecipePreparation(ContractModel):
    cooking_minutes: int | None = Field(default=None, ge=1)
    difficulty: str | None = None
    cuisine: str | None = None


class RecipeRecord(ContractModel):
    # Preserve the data team's public source ID, independent of internal DB UUIDs.
    recipe_id: str = Field(pattern=RECIPE_ID_PATTERN)
    name: str
    category: str | None
    cooking_method: str | None
    hashtag: str | None
    images: RecipeImages
    ingredients_text: str | None
    ingredients: list[RecipeIngredient]
    steps: list[RecipeStep]
    missing_step_nos: list[int]
    nutrition: RecipeNutrition
    # None until the recipe's active revision has been mapped to foods.
    computed_nutrition: ComputedNutrition | None = None
    sodium_tip: str | None
    allergens: RecipeAllergens
    quality: RecipeQuality
    source: RecipeSource
    preparation: RecipePreparation | None = None


WelfareScope = Literal["central_nationwide", "local"]


class WelfareListQuery(PageQuery):
    # None lists central and local services. With region (and district), order is
    # the district's services, then province-wide, then nationwide (data services_for).
    scope: WelfareScope | None = None
    region: str | None = Field(default=None, min_length=1, max_length=50)
    district: str | None = Field(default=None, min_length=1, max_length=50)

    @model_validator(mode="after")
    def district_requires_region(self):
        if self.district is not None and self.region is None:
            raise ValueError("district requires region")
        return self


class WelfareRecommendationRequest(ContractModel):
    age: int = Field(ge=0, le=120)
    region: str = Field(min_length=1, max_length=50)
    district: str | None = Field(default=None, min_length=1, max_length=50)
    lives_alone: bool | None = None
    limit: int = Field(default=5, ge=1, le=20)


class WelfareApplication(ContractModel):
    method: str
    description: str


class WelfareContact(ContractModel):
    name: str
    contact: str


class WelfareSource(ContractModel):
    provider: str
    source_id: str
    source_url: str
    checked_at: AwareDatetime
    detail_checked_at: AwareDatetime | None
    raw_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    revision_id: UUID | None = None


class WelfareRecord(ContractModel):
    service_id: str = Field(pattern=r"^WLF[0-9]+$")
    scope: WelfareScope
    # Region from the normalized record: central services are national, local ones
    # are province-wide (sgg null) or district services.
    region_scope: Literal["national", "province", "district"] = "national"
    ctpv: str | None = None
    sgg: str | None = None
    title: str
    summary: str
    target_text: str
    selection_text: str
    benefit_text: str
    application: list[WelfareApplication]
    contacts: list[WelfareContact]
    criteria_year: str | None
    application_status: Literal["unknown"]
    detail_state: Literal["ready", "pending"]
    quality_status: Literal["ok", "flagged", "hold"]
    issues: list[str]
    source: WelfareSource


class Page[T](ContractModel):
    items: list[T]
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)


class Recommendation[T](ContractModel):
    item: T
    reasons: list[str]


class RecommendationResult[T](ContractModel):
    items: list[Recommendation[T]]
    evaluated_at: AwareDatetime
    rules_version: str
    warnings: list[str]


class SeasonalMatch(ContractModel):
    name: str
    source_url: str
    shopping_search_url: str
    seasonal_food_id: UUID | None = None
    month: int | None = Field(default=None, ge=1, le=12)


class RecipeRecommendation(Recommendation[RecipeRecord]):
    seasonal_ingredients: list[SeasonalMatch] = Field(default_factory=list)
    matched_preferences: list[Literal["soft_food", "simple_cooking"]] = Field(
        default_factory=list
    )


class RecipeRecommendationResult(RecommendationResult[RecipeRecord]):
    recommendation_id: UUID | None = None
    items: list[RecipeRecommendation]


RecipeListResponse = SuccessResponse[Page[RecipeRecord]]
RecipeDetailResponse = SuccessResponse[RecipeRecord]
RecipeRecommendationResponse = SuccessResponse[RecipeRecommendationResult]
WelfareListResponse = SuccessResponse[Page[WelfareRecord]]
WelfareDetailResponse = SuccessResponse[WelfareRecord]
WelfareRecommendationResponse = SuccessResponse[RecommendationResult[WelfareRecord]]
