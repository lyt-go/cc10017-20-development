"""岩土工程勘察数据管理系统 后端服务入口。

启动：uvicorn app.main:app --host 127.0.0.1 --port 8000
健康检查：GET /api/health
"""
from __future__ import annotations

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.cross_module import cross_module_chain, cross_module_summary
from app.routers import ROUTERS
from app.services import pickup_flow
from app.store import store
from app.workflow_store import workflow_store

app = FastAPI(title="岩土工程勘察数据管理系统", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/health")
def health() -> dict[str, object]:
    """健康检查：确认服务已经监听、示例数据已经就绪。"""
    return {"ok": True, "app": settings.app_name, "modules": len(store.module_names())}


@app.get("/api/pickup-flow/worksheet")
def pickup_flow_worksheet(
    sample_no: str = Query(default="", description="按样品编号过滤，为空则返回全部"),
) -> dict[str, object]:
    """复验用样手续台账：签认单与送检回执对照，供工作台核对授权链条。"""
    signoffs = pickup_flow.signoffs_for_sample(sample_no) if sample_no else list(
        workflow_store.rows(pickup_flow.SIGNOFF_MODULE))
    submissions = list(workflow_store.rows(pickup_flow.SUBMISSION_MODULE))
    if sample_no:
        submissions = [
            row for row in submissions
            if pickup_flow.norm(row.get("样品编号"))
            == pickup_flow.norm(sample_no)
        ]
    linked = {
        pickup_flow.text(row.get("签认单编号"))
        for row in submissions if pickup_flow.text(row.get("签认单编号"))
    }
    completed = [
        {
            "试验编号": row.get("试验编号", ""),
            "样品编号": row.get("样品编号", ""),
            "代领签认单编号": row.get("代领签认单编号", ""),
            "实际受托人": row.get("实际受托人", ""),
            "授权范围": row.get("授权范围", ""),
            "送检回执编号": row.get("送检回执编号", ""),
            "status": row.get("status", ""),
        }
        for row in store.rows("lab_test")
        if row.get("代领签认单编号")
        and (not sample_no
             or pickup_flow.norm(row.get("样品编号"))
             == pickup_flow.norm(sample_no))
    ]
    return {
        "sample_no": sample_no,
        "signoffs": signoffs,
        "submissions": submissions,
        "completed_retests": completed,
        "unlinked_signoffs": [
            row for row in signoffs
            if pickup_flow.text(row.get("签认单编号")) not in linked
        ],
        "effective_signoff_count": sum(
            1 for row in signoffs
            if row.get("status") == pickup_flow.SIGNOFF_ACCEPTED
        ),
    }


@app.get("/api/overview")
def overview() -> dict[str, object]:
    """运营概览：把各业务模块的待处理量汇总成看板卡片。"""
    return store.overview()


@app.get("/api/cross-module/chain")
def get_cross_module_chain(
    project_id: str = Query(default="", description="按项目编号过滤，为空则返回全部项目"),
) -> dict[str, object]:
    """跨模块数据流：按项目聚合完整勘察业务流程。"""
    return cross_module_chain(project_id)


@app.get("/api/cross-module/summary")
def get_cross_module_summary() -> dict[str, object]:
    """跨模块摘要：展示全部18个模块的数据完整性统计。"""
    return cross_module_summary()


# 资源路由含 /api/{module}，必须放在 health / overview 之后注册，
# 否则固定路径会被动态路径抢先匹配。
for module in ROUTERS:
    app.include_router(module.router)