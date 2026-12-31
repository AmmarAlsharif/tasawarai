from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from uuid import uuid4

from app.agents import discovery
from app.agents.server import mcp_route, run_mcp_server
from app.config import settings
from app.routers import admin, agent_connections, brands, generations, health, keys, kit, me
from app.services.errors import (
    AgentAccessOffError,
    AgentConnectionNotFoundError,
    AgentDisconnectedError,
    BrandKitBusyError,
    BrandNotFoundError,
    DuplicateBrandNameError,
    GenerationCrashedError,
    GenerationNotFoundError,
    InvalidHistoryQueryError,
    LogoRequiredError,
    LogoUnreadableError,
    NoActiveKeyError,
    ProviderFailedError,
    ServiceError,
)

_SERVICE_ERROR_STATUS: dict[type[ServiceError], int] = {
    AgentAccessOffError: 404,
    AgentConnectionNotFoundError: 404,
    AgentDisconnectedError: 409,
    BrandKitBusyError: 409,
    BrandNotFoundError: 404,
    DuplicateBrandNameError: 409,
    GenerationCrashedError: 500,
    GenerationNotFoundError: 404,
    InvalidHistoryQueryError: 400,
    LogoRequiredError: 400,
    LogoUnreadableError: 400,
    NoActiveKeyError: 400,
    ProviderFailedError: 502,
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with run_mcp_server():
        yield


app = FastAPI(
    title="Tasawar AI API",
    description="API for Tasawar AI - Brand Management Platform",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router, tags=["health"])
app.include_router(me.router, tags=["account"])
app.include_router(agent_connections.router)
app.include_router(admin.router)
app.include_router(brands.router)
app.include_router(keys.router)
app.include_router(kit.router)
app.include_router(generations.router)
app.include_router(discovery.router)
app.router.routes.append(mcp_route)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if isinstance(exc.detail, dict) and "error" in exc.detail:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.detail,
            headers=getattr(exc, "headers", None),
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError):
    return JSONResponse(
        status_code=_SERVICE_ERROR_STATUS[type(exc)],
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "request_id": str(uuid4()),
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    request: Request, exc: RequestValidationError
):
    errors = exc.errors()
    name_error = next(
        (
            error.get("msg")
            for error in errors
            if any(part == "name" for part in error.get("loc", []))
        ),
        None,
    )
    message = name_error or "Invalid request payload"
    return JSONResponse(
        status_code=400,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": message,
                "request_id": str(uuid4()),
            }
        },
    )


@app.get("/")
async def root():
    return {
        "message": "Tasawar AI API",
        "version": "0.1.0",
        "status": "running",
    }
