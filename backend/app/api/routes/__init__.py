"""API route modules, assembled into one router."""

from fastapi import APIRouter

from app.api.routes import auth, health, reports, verifications

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(verifications.router)
api_router.include_router(reports.router)

__all__ = ["api_router"]
