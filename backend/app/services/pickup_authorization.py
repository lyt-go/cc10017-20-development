"""代领签认单领域服务：限定工程、样品与用途的留样代领授权。"""
from __future__ import annotations

from typing import Any

from app.services import pickup_flow
from app.services.base import BaseModuleService
from app.workflow_store import workflow_store


class PickupAuthorizationService(BaseModuleService):
    MODULE = pickup_flow.SIGNOFF_MODULE
    ENTITY = "代领签认单"
    LIST_FIELDS = pickup_flow.SIGNOFF_FIELDS
    REQUIRED_FIELDS = ["工程编号", "样品编号", "用途", "指定受托人"]
    STATUS_ORDER = [
        pickup_flow.SIGNOFF_PENDING,
        pickup_flow.SIGNOFF_ACCEPTED,
        pickup_flow.SIGNOFF_COMPLETED,
        pickup_flow.SIGNOFF_REVOKED,
    ]
    ACTION_RULES = {
        "接单": pickup_flow.SIGNOFF_ACCEPTED,
        "接单领用": pickup_flow.SIGNOFF_ACCEPTED,
        "领取": pickup_flow.SIGNOFF_ACCEPTED,
        "撤销授权": pickup_flow.SIGNOFF_REVOKED,
        "撤销": pickup_flow.SIGNOFF_REVOKED,
    }
    NEGATIVE_ACTIONS: list[str] = []

    def list_entries(self, *, filters=None, keyword=None, status=None,
                     page: int = 1, size: int = 20):
        return pickup_flow.list_workflow(
            self.MODULE, keyword=keyword or "", status=status or "",
            filters=filters, page=page, size=size)

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return workflow_store.find(self.MODULE, entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        row, message = pickup_flow.create_signoff(values)
        if row is None:
            return None, message
        return row, ""

    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        values = values or {}
        operator = pickup_flow.take(
            values, "操作人", "受托人", "领用人", "operator", "trustee"
        )
        if action in pickup_flow.ACCEPT_ACTIONS:
            row, message = pickup_flow.accept_signoff(entry_id, operator)
        elif action in pickup_flow.REVOKE_ACTIONS:
            reason = pickup_flow.take(values, "撤销原因", "原因", "remark", "备注说明")
            row, message = pickup_flow.revoke_signoff(entry_id, operator, reason)
        else:
            known = workflow_store.find(self.MODULE, entry_id)
            if known is None:
                return None, f"{self.ENTITY} {entry_id} 不存在", None
            return None, (
                f"动作「{action}」不属于代领签认单可执行范围，"
                "可用动作：接单领用、撤销授权"
            ), None
        return row, message, None

    def domain_snapshot(self) -> dict[str, Any]:
        rows = workflow_store.rows(self.MODULE)
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": "复验留样代领签认单",
            "count": len(rows),
            "by_status": {
                status: sum(1 for row in rows if row.get("status") == status)
                for status in self.STATUS_ORDER
            },
            "abnormal": 0,
        }


class SampleSubmissionService(BaseModuleService):
    MODULE = pickup_flow.SUBMISSION_MODULE
    ENTITY = "送检回执"
    LIST_FIELDS = pickup_flow.SUBMISSION_FIELDS
    REQUIRED_FIELDS = ["签认单编号", "实际送样经办人"]
    STATUS_ORDER = [
        pickup_flow.SUBMISSION_IN_FLIGHT,
        pickup_flow.SUBMISSION_ACCEPTED,
        pickup_flow.SUBMISSION_REJECTED,
        pickup_flow.SUBMISSION_INVALID,
        pickup_flow.SUBMISSION_COMPLETED,
    ]
    ACTION_RULES = {"受理回执": pickup_flow.SUBMISSION_ACCEPTED}
    NEGATIVE_ACTIONS: list[str] = []

    def list_entries(self, *, filters=None, keyword=None, status=None,
                     page: int = 1, size: int = 20):
        return pickup_flow.list_workflow(
            self.MODULE, keyword=keyword or "", status=status or "",
            filters=filters, page=page, size=size)

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return workflow_store.find(self.MODULE, entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        row, message = pickup_flow.create_submission(values)
        if row is None:
            return None, message
        return row, ""

    def domain_snapshot(self) -> dict[str, Any]:
        rows = workflow_store.rows(self.MODULE)
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": "土样送检回执",
            "count": len(rows),
            "by_status": {
                status: sum(1 for row in rows if row.get("status") == status)
                for status in self.STATUS_ORDER
            },
            "abnormal": 0,
        }
