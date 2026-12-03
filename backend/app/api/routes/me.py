from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.auth.deps import get_principal
from app.auth.models import AuthenticatedPrincipal
from app.pipeline.unified_service import unified_category, unified_overview
from app.contracts.unified_health import CategoryDetail, UnifiedOverview
from app.contracts.me import MeResponse
from app.contracts.overview import HealthOverview
from app.db.session import get_db
from app.pipeline.health_overview import build_health_overview
from app.pipeline.health_snapshot import build_personal_health_snapshot
from app.pipeline.me_service import build_me_response
from app.providers.registry import ProviderRegistry, get_registry

router = APIRouter()


@router.get("/me", response_model=MeResponse)
def me(
    principal: AuthenticatedPrincipal = Depends(get_principal),
    registry: ProviderRegistry = Depends(get_registry),
    db: Session = Depends(get_db),
    language: str | None = Query(default=None),
) -> MeResponse:
    return build_me_response(principal, registry, language=language, db=db)


@router.get("/me/biomarkers-overview", response_model=HealthOverview)
def health_overview(
    principal: AuthenticatedPrincipal = Depends(get_principal),
    registry: ProviderRegistry = Depends(get_registry),
    db: Session = Depends(get_db),
) -> HealthOverview:
    """Latest values with history, active insights, scores and reports for the home dashboard."""
    return build_health_overview(build_personal_health_snapshot(principal, registry, db=db))


@router.get("/me/health-overview", response_model=UnifiedOverview)
def unified_health_overview(
    principal: AuthenticatedPrincipal = Depends(get_principal),
    registry: ProviderRegistry = Depends(get_registry),
    db: Session = Depends(get_db),
) -> UnifiedOverview:
    """Blood results and Bio-AI risks in one set of health categories. Values are the reports' own."""
    return unified_overview(principal, registry, db)


@router.get("/me/health-overview/{category_id}", response_model=CategoryDetail)
def unified_health_category(
    category_id: str,
    principal: AuthenticatedPrincipal = Depends(get_principal),
    registry: ProviderRegistry = Depends(get_registry),
    db: Session = Depends(get_db),
) -> CategoryDetail:
    detail = unified_category(principal, registry, category_id, db)
    if detail is None:
        raise HTTPException(status_code=404, detail="That health category has no results.")
    return detail

