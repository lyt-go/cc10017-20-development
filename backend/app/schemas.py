"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None
    # 领域动作附加的核对结果，例如“开始试验”返回的本轮用样授权核验。
    verification: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    action: str
    remark: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    operator: str | None = None

    def merged_values(self) -> dict[str, Any]:
        """把 values 与顶层业务字段合并，兼容两种提交写法。"""
        merged = dict(self.values)
        extras = self.model_extra or {}
        for key, value in extras.items():
            merged.setdefault(key, value)
        if self.operator:
            merged.setdefault("operator", self.operator)
            merged.setdefault("操作人", self.operator)
        if self.remark:
            merged.setdefault("备注说明", self.remark)
        return merged
