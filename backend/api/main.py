"""
Mira Backend API - Main Application

FastAPI application for the Mira AI Fashion Assistant.
Provides RESTful API endpoints for authentication, closet management,
outfit generation, and AI-powered fashion conversations.
"""

import os
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from dotenv import load_dotenv

# Load environment variables
env_path = Path(__file__).parent.parent / '.env'
load_dotenv(env_path)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Import routes
from api.routes import (
    auth_router,
    user_router,
    closet_router,
    outfits_router,
    conversation_router,
    pinterest_router,
    livekit_router,
    photo_grading_router,
    profile_router,
    mart_router
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup
    logger.info("Starting Mira Backend API...")
    
    # Run database migrations if needed
    try:
        from services.storage.closet_db import ClosetDatabase
        db = ClosetDatabase()
        
        # Run migration script
        migration_path = Path(__file__).parent.parent / 'services' / 'storage' / 'migrations' / '002_api_extensions.sql'
        if migration_path.exists():
            with db.get_connection() as conn:
                cursor = conn.cursor()
                with open(migration_path, 'r') as f:
                    cursor.execute(f.read())
                logger.info("Database migrations applied successfully")
    except Exception as e:
        logger.warning(f"Could not run migrations: {e}")
    
    logger.info("Mira Backend API started successfully")
    
    yield
    
    # Shutdown
    logger.info("Shutting down Mira Backend API...")


# Create FastAPI application
app = FastAPI(
    title="Mira Backend API",
    description="AI Fashion Assistant API - Provides endpoints for closet management, outfit generation, and AI-powered style conversations.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan
)

# Configure CORS
# In production, replace with specific origins
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "*").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS if ALLOWED_ORIGINS != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset", "X-Error-Code"]
)


@app.middleware("http")
async def add_rate_limit_headers(request: Request, call_next: Callable) -> Response:
    """Add rate limit headers to responses."""
    response = await call_next(request)
    
    # Default rate limit headers (actual values set by endpoints)
    if "X-RateLimit-Limit" not in response.headers:
        response.headers["X-RateLimit-Limit"] = "100"
    if "X-RateLimit-Remaining" not in response.headers:
        response.headers["X-RateLimit-Remaining"] = "99"
    
    return response


@app.middleware("http")
async def log_requests(request: Request, call_next: Callable) -> Response:
    """Log all incoming requests."""
    logger.info(f"{request.method} {request.url.path}")
    response = await call_next(request)
    logger.info(f"{request.method} {request.url.path} - {response.status_code}")
    return response


# Custom exception handler
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Custom HTTP exception handler with consistent error format."""
    error_code = None
    if exc.headers and "X-Error-Code" in exc.headers:
        error_code = exc.headers["X-Error-Code"]
    
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error": exc.detail,
            "code": error_code
        },
        headers={k: v for k, v in (exc.headers or {}).items() if k != "X-Error-Code"}
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle unexpected exceptions."""
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "error": "An unexpected error occurred",
            "code": "INTERNAL_ERROR"
        }
    )


# Include routers
app.include_router(auth_router)
app.include_router(user_router)
app.include_router(closet_router)
app.include_router(outfits_router)
app.include_router(conversation_router)
app.include_router(pinterest_router)
app.include_router(livekit_router)
app.include_router(photo_grading_router)
app.include_router(profile_router)
app.include_router(mart_router)


# Health check endpoint
@app.get("/health", tags=["Health"])
async def health_check():
    """
    Health check endpoint.
    Returns server status and basic information.
    """
    return {
        "status": "healthy",
        "version": "1.0.0",
        "service": "mira-backend"
    }


# Root endpoint
@app.get("/", tags=["Root"])
async def root():
    """
    Root endpoint.
    Returns API information.
    """
    return {
        "name": "Mira Backend API",
        "version": "1.0.0",
        "description": "AI Fashion Assistant API",
        "docs": "/docs",
        "health": "/health"
    }


if __name__ == "__main__":
    import uvicorn
    
    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", "8000"))
    
    uvicorn.run(
        "api.main:app",
        host=host,
        port=port,
        reload=True,
        log_level="info"
    )
