"""Public recipe IDs remain stable when additional providers are imported."""

LEGACY_RECIPE_PROVIDER = "foodsafetykorea:COOKRCP01"
EPIS_RECIPE_PROVIDER = "epis:TI_RECIPE"
RECIPE_PROVIDERS = (LEGACY_RECIPE_PROVIDER, EPIS_RECIPE_PROVIDER)
RECIPE_ID_PATTERN = r"^(?:epis:)?[0-9]+$"


def public_recipe_id(provider: str, source_id: str) -> str:
    if provider == LEGACY_RECIPE_PROVIDER:
        return source_id
    if provider == EPIS_RECIPE_PROVIDER:
        return f"epis:{source_id}"
    raise ValueError("Unsupported recipe provider")


def recipe_identity(recipe_id: str) -> tuple[str, str]:
    if recipe_id.startswith("epis:"):
        return EPIS_RECIPE_PROVIDER, recipe_id.removeprefix("epis:")
    return LEGACY_RECIPE_PROVIDER, recipe_id
