"""室内试验领域服务：开始试验时核验本轮复验用样授权。"""
from __future__ import annotations

import threading
from typing import Any

from app.services import pickup_flow
from app.services.base import BaseModuleService
from app.store import store

# 状态校验与授权核验必须在一个临界区里完成，否则两个试验员同时开验时
# 都可能看到“待试验”，导致同一份回执被用两次。
_start_lock = threading.Lock()


class LabTestService(BaseModuleService):
    MODULE = "lab_test"
    ENTITY = "试验记录"
    LIST_FIELDS = ["试验编号", "样品编号", "试验项目", "试验方法", "试验结果", "试验人", "试验日期", "备注说明"]
    REQUIRED_FIELDS = ["试验编号", "样品编号", "试验项目"]
    STATUS_ORDER = ["待试验", "试验中", "已报告", "需重做"]
    ACTION_RULES = {"开始试验": "试验中", "提交报告": "已报告", "申请重做": "需重做"}
    NEGATIVE_ACTIONS: list[str] = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", None
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围", None

        if action == "开始试验":
            with _start_lock:
                if entry.get("status") not in {"待试验", "需重做"}:
                    return None, (
                        f"试验记录 {entry.get('试验编号')} 当前状态为 {entry.get('status')}，"
                        "不能重复开始试验"
                    ), None
                verification = self._verify_before_start(entry, values)
                if verification is not None and verification.get("批准结果") != "批准":
                    return None, (
                        f"开始试验未获批准：{verification.get('原因')}"
                    ), verification
                entry["status"] = self.ACTION_RULES[action]
                entry["pending"] = True
                entry["abnormal"] = False
            if verification is not None:
                entry["代领签认单编号"] = verification.get("签认单编号", "")
                entry["实际受托人"] = verification.get("实际受托人", "")
                entry["授权范围"] = verification.get("授权范围", "")
                entry["送检回执编号"] = verification.get("送检回执编号", "")
                entry["用样核对结果"] = verification.get("批准结果", "")
                return entry, (
                    f"试验记录已开始试验，样本 {entry.get('样品编号')} 的授权核验通过："
                    f"实际送样经办人 {verification.get('实际送样经办人')}，"
                    f"授权范围 {verification.get('授权范围')}"
                ), verification
            return entry, f"{self.ENTITY}已{action}", None

        if action == "提交报告":
            entry["status"] = self.ACTION_RULES[action]
            entry["pending"] = False
            entry["abnormal"] = False
            finished = pickup_flow.complete_signoff_for_test(
                str(entry.get("试验编号") or ""))
            if finished is not None:
                entry["实际受托人"] = finished.get("实际受托人", "")
                entry["授权范围"] = finished.get("授权范围", "")
                entry["代领签认单编号"] = finished.get("签认单编号", "")
                return entry, (
                    f"试验报告已提交，复验签认 {finished.get('签认单编号')} 归档："
                    f"实际受托人 {finished.get('实际受托人')}，"
                    f"授权范围 {finished.get('授权范围')}"
                ), None
            return entry, f"{self.ENTITY}已{action}", None

        entry["status"] = self.ACTION_RULES[action]
        entry["pending"] = action != "提交报告"
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}", None

    def _verify_before_start(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> dict[str, Any] | None:
        """只有涉及复验留样的试验才走代领授权核验；普通试验保持原有流程。"""
        sample = str(entry.get("样品编号") or "")
        purpose = pickup_flow.take(values, "用途", "purpose") or str(
            entry.get("试验项目") or "")
        receipt = pickup_flow.take(
            values, "送检回执编号", "回执编号", "receipt_no", "submission_no")
        project = pickup_flow.take(values, "工程编号", "项目编号", "project_id")
        test_no = str(entry.get("试验编号") or "")

        is_retest = "复验" in purpose or "复验" in str(entry.get("备注说明") or "")
        related = pickup_flow.signoffs_for_sample(sample, project)
        if not receipt and not related and not is_retest:
            return None
        if not receipt:
            latest = pickup_flow.latest_receipt_for_sample(sample, purpose)
            return {
                "批准结果": "不批准",
                "原因": (
                    f"样品 {sample} 属于复验留样，开始试验必须提供送检回执并核对代领签认；"
                    + (
                        f"当前最新回执为 {latest.get('送检回执编号')}"
                        if latest else "当前没有可用的送检回执"
                    )
                ),
                "实际送样经办人": "",
                "授权范围": "",
                "签认单编号": "",
                "送检回执编号": "",
                "需要重新办理送检": latest is None,
                "建议送检回执编号": str((latest or {}).get("送检回执编号") or ""),
            }
        return pickup_flow.verify_for_test(
            test_no=test_no,
            sample_no=sample,
            purpose=purpose,
            receipt_no=receipt,
            project_no=project,
        )
