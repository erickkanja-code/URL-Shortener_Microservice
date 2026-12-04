"""The health check endpoint, GET /health.

Used by Docker, load balancers and monitoring tools to ask "is this
instance able to serve requests?". It needs no login, and its answer says
only which dependency is down, never why.
"""

from fastapi import APIRouter, Response

from app.api.deps import SessionDep
from app.schemas.health import HealthResponse, HealthStatus
from app.services.health import check_health

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse, "description": "A dependency is down"}},
)
def health(db: SessionDep, response: Response) -> HealthResponse:
    """Check that the database and Redis are reachable.

    Returns 200 when everything is up, and 503 Service Unavailable when
    anything is down, with the status of each dependency in both cases.
    """
    result = check_health(db)
    if result.status == HealthStatus.UNAVAILABLE:
        response.status_code = 503
    return result