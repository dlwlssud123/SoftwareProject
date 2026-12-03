"""Database models; importing this package registers migration metadata."""

from app.models.ai import AIUsageBucket  # noqa: F401
from app.models.auth import (  # noqa: F401
    AdminCredential,
    AdminLoginBucket,
    AuthSession,
    KakaoIdentity,
    User,
)
from app.models.community import CommunityBlock, CommunityPost, CommunityReport  # noqa: F401
from app.models.content import (  # noqa: F401
    GuideAuditEvent,
    LifeGuide,
    MealFacility,
    SeasonalFood,
    SeasonalIngredient,
    SeasonalRecipeLink,
)
from app.models.data_retry import DataRetryRequest, DataRetryWorker  # noqa: F401
from app.models.jobs import JobRun  # noqa: F401
from app.models.profile import Profile  # noqa: F401
from app.models.public_data import (  # noqa: F401
    DataImportRun,
    Food,
    FoodRevision,
    Recipe,
    RecipeIngredient,
    RecipeRevision,
    RecipeStep,
)
from app.models.quality import DataQualityReview  # noqa: F401
from app.models.recipe_nutrition import (  # noqa: F401
    RecipeComputedNutrition,
    RecipeIngredientFood,
)
from app.models.source_review import SourceContentReview, SourceReviewEvent  # noqa: F401
from app.models.topic_requests import ContentTopicRequest, TopicRequestAudit  # noqa: F401
from app.models.usage import UsageEvent  # noqa: F401
from app.models.user_data import (  # noqa: F401
    MealCreateRequest,
    MealLog,
    MealLogItem,
    MealPlanEntry,
    RecommendationItem,
    RecommendationRun,
    SavedRecipe,
    SavedWelfareService,
    ShoppingCheck,
)
from app.models.welfare import WelfareNotice, WelfareRevision, WelfareService  # noqa: F401
