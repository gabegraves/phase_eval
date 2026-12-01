"""Main FastAPI application for AgentXRD GUI backend."""

import os
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from phaseeval.workbench import case_manifest_review, case_review, composition_routes, dashboard, data_review, giwaxs_routes, gixrd_agent, gixrd_calibration, gixrd_data_review, gixrd_evaluation, gixrd_effort, gixrd_judges, gixrd_review, gixrd_routing, gixrd_task_runs, gixrd_tasks, gixrd_training, label_routes, live_tracking, native_tracking, page_routes, scorecard, training_signature
from phaseeval.workbench.executors import default_registry
from phaseeval.workbench.labels import ExposureLedger
from phaseeval.workbench.seams import public_seams
from phaseeval.workbench.store import WorkbenchStore

from .auth import PrincipalAuthenticator
from .models import HealthResponse
from .routes import attempts, capabilities
from .state import app_state

# This repository ships the PhaseEval workbench only. The AgentXRD analysis pipeline's
# routes are not part of it.
pipeline_routers: tuple = ()

# Create FastAPI app
app = FastAPI(
    title="AgentXRD API",
    description="FastAPI backend for AgentXRD multiphase XRD analysis",
    version="1.0.0",
)


def configure_workbench(store: WorkbenchStore, authenticator: PrincipalAuthenticator) -> None:
    """Install the attempt-tree store and bearer authentication every /api/attempts route uses."""
    app.state.workbench_store = store
    app.state.attempt_authenticator = authenticator


def configure_workbench_from_environment(
    environment: Mapping[str, str] | None = None,
) -> None:
    """AXA_API_PRINCIPALS_FILE and AXA_WORKBENCH_ROOT, both absolute, configured together. The
    store executes refits live through the BGMN registry; the server runs in bgmn.slice
    (scripts/serve_workbench.sh) so every refit inherits the slice."""
    configured = os.environ if environment is None else environment
    principal_file = configured.get("AXA_API_PRINCIPALS_FILE")
    store_root = configured.get("AXA_WORKBENCH_ROOT")
    if not principal_file and not store_root:
        return
    if not principal_file or not store_root:
        raise ValueError("AXA_API_PRINCIPALS_FILE and AXA_WORKBENCH_ROOT must be configured together")
    root = Path(store_root)
    if not root.is_absolute():
        raise ValueError("AXA_WORKBENCH_ROOT must be absolute")
    store = WorkbenchStore(
        root,
        default_registry().run,
        public_seams(),
        lambda: datetime.now(UTC),
        import_root=Path(configured.get("AXA_WORKBENCH_IMPORT_ROOT", str(root / "imports"))),
        exposure=ExposureLedger(root),
    )
    configure_workbench(store, PrincipalAuthenticator.from_file(principal_file))


# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Include routers
@app.middleware("http")
async def private_inspector_responses(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await native_tracking.local_browser_session(request, call_next)
    if request.url.path == "/api/attempts" or request.url.path.startswith(("/api/attempts/", "/native/mlflow/", *native_tracking.LANGFUSE_PATHS)):
        response.headers["Cache-Control"] = "no-store"
        vary = response.headers.get("Vary")
        response.headers["Vary"] = f"{vary}, Authorization" if vary else "Authorization"
    return response


app.include_router(page_routes.router)  # W3 view: /workbench and the review data routes
app.include_router(data_review.router)
app.include_router(case_manifest_review.router)  # owner sign-off of a case manifest (D3)
app.include_router(training_signature.router)  # owner approval of D3 and the reward version (d3-approval.v1)
app.include_router(gixrd_data_review.router)  # owner data review of a completed GIXRD agent run
app.include_router(live_tracking.router)
app.include_router(native_tracking.router)
app.include_router(gixrd_effort.router)
app.include_router(gixrd_review.router)  # GIXRD profile review: /gixrd and /api/attempts/gixrd
app.include_router(gixrd_agent.router)  # owner-started local-model agent runs on a GIXRD measurement
app.include_router(gixrd_routing.router)  # owner queue of GIXRD runs routed by uncalibrated judge-model assessments
app.include_router(gixrd_judges.router)  # owner-started judge reviews of those runs through the owner's Claude and ChatGPT subscriptions
app.include_router(gixrd_calibration.router)
app.include_router(gixrd_tasks.router)
app.include_router(gixrd_evaluation.router)
app.include_router(gixrd_training.router)
app.include_router(gixrd_task_runs.router)  # owner-only staged decision tasks and their answer keys
app.include_router(giwaxs_routes.router)
app.include_router(case_review.router)  # owner case review: /api/attempts/case-review
app.include_router(attempts.router)
for pipeline_router in pipeline_routers:
    app.include_router(pipeline_router)

# Workbench routers from other units (labels, page, chemistry) are included here, each with
# bearer auth on every route through attempts.authenticate_principal (R29). They may share the
# /api/attempts prefix: attempts.router matches digests only as 64 lowercase hex.
app.include_router(label_routes.router)  # W2 labels: snapshots, labels, reveal, step feedback
app.include_router(composition_routes.router)  # W5: typed composition input (N9)
app.include_router(dashboard.router)  # W6: /dashboard redirects to /scorecard; the admin-only dashboard data
app.include_router(scorecard.router)  # eval scorecard: /scorecard and the admin-only scorecard data
app.include_router(capabilities.router)  # what this server can run: refit needs BGMN


# Mount static files for frontend (if build exists)
FRONTEND_BUILD_DIR = Path(__file__).parent.parent.parent.parent / "frontend" / "dist"

if FRONTEND_BUILD_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_BUILD_DIR), html=True), name="static")


# Health check endpoint
@app.get("/api/health", response_model=HealthResponse)
async def health_check():
    """Health check endpoint.

    Returns:
        - status: "ok" if service is running
        - version: API version
        - pipeline_ready: Whether pipeline dependencies are available
        - num_uploaded_patterns: Number of patterns in memory
        - num_active_jobs: Number of running analysis jobs
    """
    stats = app_state.get_stats()

    # Check if pipeline dependencies are available
    pipeline_ready = False  # the analysis pipeline is not shipped

    return HealthResponse(
        status="ok",
        version="1.0.0",
        pipeline_ready=pipeline_ready,
        num_uploaded_patterns=stats["num_patterns"],
        num_active_jobs=stats["num_active_jobs"],
    )


# Root endpoint
@app.get("/api")
async def root():
    """API root endpoint."""
    return {
        "name": "AgentXRD API",
        "version": "1.0.0",
        "description": "FastAPI backend for multiphase XRD analysis",
        "endpoints": {
            "health": "/api/health",
            "upload": "/api/upload",
            "analyze": "/api/analyze",
            "results": "/api/results",
            "export": "/api/export",
            "phases": "/api/phases",
            "viewer": "/api/viewer",
            "diffract": "/api/diffract",
            "attempts": "/api/attempts",
            "websocket": "/api/ws/progress/{job_id}",
        },
    }


# Startup event
@app.on_event("startup")
async def startup_event():
    """Initialize resources on startup."""
    if not hasattr(app.state, "workbench_store") and not hasattr(app.state, "attempt_authenticator"):
        configure_workbench_from_environment()


# Shutdown event
@app.on_event("shutdown")
async def shutdown_event():
    """Clean up resources on shutdown."""
    # Clean up any temp files
    pass


# Global exception handler
@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    """Handle uncaught exceptions."""
    if request.url.path == "/api/attempts" or request.url.path.startswith(("/api/attempts/", "/native/mlflow/", *native_tracking.LANGFUSE_PATHS)):
        return JSONResponse(
            status_code=500,
            content={"error": "Internal server error", "status_code": 500},
            headers={"Cache-Control": "no-store", "Vary": "Authorization"},
        )
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": str(exc), "status_code": 500},
    )


# 404 handler for API routes
@app.exception_handler(404)
async def not_found_handler(request, exc):
    """Handle 404 errors."""
    return JSONResponse(
        status_code=404,
        content={
            "error": "Not found",
            "detail": f"Endpoint {request.url.path} not found",
            "status_code": 404,
        },
    )


if __name__ == "__main__":
    import uvicorn

    # Run server
    uvicorn.run("phaseeval.api.app:app", host="0.0.0.0", port=8000, reload=True, log_level="info")
