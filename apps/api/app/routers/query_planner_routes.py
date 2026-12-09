from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..api.deps import require_admin
from ..database import get_db
from ..schemas.query_planner_routes import (
    PlannerRouteCompareRequest,
    PlannerRouteCompareResponse,
    PlannerRouteSwitchRequest,
    PlannerRoutesResponse,
)
from ..services.query_planner_routes_service import (
    PlannerRouteError,
    compare_planner_routes,
    list_planner_routes,
    switch_planner_route,
)

router = APIRouter(prefix="/settings/planner-routes", tags=["planner-routes"])


@router.get("", response_model=PlannerRoutesResponse)
def get_planner_routes(
    _: object = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PlannerRoutesResponse:
    """List the query planner routes and which one is the active system route."""
    return PlannerRoutesResponse.model_validate(list_planner_routes(db, probe=True))


@router.put("/active", response_model=PlannerRoutesResponse)
def put_active_planner_route(
    body: PlannerRouteSwitchRequest,
    _: object = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PlannerRoutesResponse:
    """Switch the system planner route. Takes effect on the next search."""
    try:
        payload = switch_planner_route(db, body.profile_id)
    except PlannerRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return PlannerRoutesResponse.model_validate(payload)


@router.post("/compare", response_model=PlannerRouteCompareResponse)
def post_compare_planner_routes(
    body: PlannerRouteCompareRequest,
    _: object = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PlannerRouteCompareResponse:
    """Run one query through every enabled route and return all outcomes."""
    try:
        payload = compare_planner_routes(
            db,
            project_id=body.project_id,
            query=body.query,
            page_size=body.page_size,
        )
    except PlannerRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return PlannerRouteCompareResponse.model_validate(payload)
