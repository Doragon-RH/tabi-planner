from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.health import router as health_router
from app.api.places import create_places_router
from app.api.planning import router as planning_router
from app.api.routing import create_routing_router
from app.api.trips import create_trips_router
from app.core.config import Settings
from app.core.http_limits import HostedRequestLimits
from app.services.billing.local_test_grants import configured_test_grants
from app.services.optimization.hosted_api import configured_hosted_api_jobs
from app.services.optimization.runtime_queue import configured_optimization_jobs
from app.services.places.catalog_reader import CatalogUnavailable
from app.services.places.runtime_catalog import configured_local_catalog


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings.from_env()
    application = FastAPI(
        title="tabi-planner API",
        version="0.1.0",
        docs_url="/docs" if config.app_env == "local" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if config.app_env == "local" else None,
    )
    if config.app_env != "local":
        application.add_middleware(HostedRequestLimits)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @application.exception_handler(CatalogUnavailable)
    async def catalog_unavailable(request: Request, exc: CatalogUnavailable) -> JSONResponse:
        return JSONResponse({"detail": "Facility catalog unavailable"}, status_code=503)

    application.include_router(health_router)
    application.include_router(planning_router)
    application.include_router(
        create_places_router(
            configured_local_catalog(config.app_env),
            enable_recommendations=config.app_env == "local",
            require_reviewed_catalog=config.app_env != "local",
        )
    )
    hosted_jobs = configured_hosted_api_jobs(config.app_env)
    jobs = hosted_jobs if hosted_jobs is not None else configured_optimization_jobs(config.app_env)
    grants = configured_test_grants() if jobs is not None and config.app_env == "local" else None
    grant_source = grants.grants_for if grants is not None else None
    application.include_router(create_trips_router(jobs=jobs, grant_source=grant_source))
    application.include_router(create_routing_router(enabled=config.app_env == "local"))
    return application


app = create_app()
