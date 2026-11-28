"""土样采集领域服务：复验留样送检登记必须关联代领签认单。"""
from __future__ import annotations

from typing import Any

from app.services import pickup_flow
from app.services.base import BaseModuleService
from app.store import store


class SoilSampleService(BaseModuleService):
    MODULE = "soil_sample"
    ENTITY = "土样档案"
    LIST_FIELDS = ["样品编号", "取样钻孔", "取样深度(m)", "样品类型", "取样方法", "取样人", "取样日期", "备注说明"]
    REQUIRED_FIELDS = ["样品编号", "取样钻孔", "取样深度(m)"]
    STATUS_ORDER = ["待取样", "已取样", "已送检", "检测完成"]
    ACTION_RULES = {"登记样品": "已取样", "送检登记": "已送检", "确认结果": "检测完成"}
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
        if action == "送检登记":
            return self._submit(entry, values)

        entry["status"] = self.ACTION_RULES[action]
        entry["pending"] = action != "确认结果"
        entry["abnormal"] = False
        return entry, f"{self.ENTITY}已{action}", None

    def _submit(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        """送检登记：新办回执或沿用已有回执，都必须能追溯到代领签认。"""
        sample = str(entry.get("样品编号") or "")
        project = pickup_flow.take(values, "工程编号", "项目编号") or self._project_of(sample)
        signoff_no = pickup_flow.take(
            values, "签认单编号", "代领签认单", "signoff_no", "authorization_no")
        receipt_no = pickup_flow.take(
            values, "送检回执编号", "回执编号", "receipt_no")
        purpose = pickup_flow.take(values, "用途", "purpose") or "复验"
        handler = pickup_flow.take(
            values, "实际送样经办人", "送样人", "经办人", "operator")
        related = pickup_flow.signoffs_for_sample(sample, project)

        if not receipt_no and not signoff_no:
            if related or "复验" in str(entry.get("备注说明") or ""):
                return None, (
                    f"样品 {sample} 是复验留样，送检登记必须关联代领签认单"
                    "（提供 签认单编号 或 送检回执编号）"
                ), None
            entry["status"] = self.ACTION_RULES["送检登记"]
            entry["pending"] = True
            return entry, f"{self.ENTITY}已送检登记", None

        if receipt_no:
            submission = pickup_flow.find_submission(receipt_no)
            if submission is None:
                return None, f"送检回执 {receipt_no} 不存在", None
            if pickup_flow.norm(submission.get("样品编号")) != pickup_flow.norm(sample):
                return None, (
                    f"送检回执 {receipt_no} 属于样品 {submission.get('样品编号')}，"
                    f"与当前样品 {sample} 不一致"
                ), None
            if submission.get("status") in {
                pickup_flow.SUBMISSION_REJECTED, pickup_flow.SUBMISSION_INVALID
            }:
                return None, (
                    f"送检回执 {receipt_no} 已{submission.get('status')}，不能作为送检凭据"
                ), None
        else:
            receipt, message = pickup_flow.create_submission({
                "签认单编号": signoff_no,
                "工程编号": project,
                "样品编号": sample,
                "用途": purpose,
                "实际送样经办人": handler,
                "送检班组": pickup_flow.take(values, "送检班组", "班组"),
                "登记人": pickup_flow.take(values, "登记人", "保管员", "operator"),
                "备注说明": pickup_flow.take(values, "备注说明", "remark"),
            })
            if receipt is None:
                return None, message, None
            submission = receipt

        entry["status"] = self.ACTION_RULES["送检登记"]
        entry["pending"] = True
        entry["送检回执编号"] = pickup_flow.text(submission.get("送检回执编号"))
        entry["代领签认单编号"] = pickup_flow.text(submission.get("签认单编号"))
        entry["实际送样经办人"] = pickup_flow.text(submission.get("实际送样经办人"))
        entry["授权范围"] = pickup_flow.text(submission.get("授权范围"))
        return entry, (
            f"{self.ENTITY}已送检登记，关联代领签认单 "
            f"{submission.get('签认单编号')}，回执 {submission.get('送检回执编号')}"
        ), None

    def _project_of(self, sample: str) -> str:
        row = next(
            (r for r in store.rows(self.MODULE) if r.get("样品编号") == sample), None)
        if row is None:
            return ""
        borehole = str(row.get("取样钻孔") or "")
        for item in store.rows("borehole_record"):
            if item.get("钻孔编号") == borehole:
                return str(item.get("所属项目") or "")
        return ""
