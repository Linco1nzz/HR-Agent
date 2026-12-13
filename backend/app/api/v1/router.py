"""v1 路由汇总。新增业务路由时在此 include。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.endpoints import (
    agent,
    ai,
    auth,
    conversations,
    documents,
    email_configs,
    exams,
    health,
    interview_plans,
    jds,
    knowledge_bases,
    resume_evaluations,
    scoring_criteria,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(agent.router)
api_router.include_router(ai.router)
api_router.include_router(jds.router)
api_router.include_router(scoring_criteria.router)
api_router.include_router(resume_evaluations.router)
api_router.include_router(interview_plans.router)
api_router.include_router(exams.router)
api_router.include_router(email_configs.router)
api_router.include_router(knowledge_bases.router)
api_router.include_router(documents.router)
api_router.include_router(conversations.router)
