"""复验留样代领签认与土样送检回执的领域逻辑。

手续链：

  代领签认单（限定工程/样品/用途，指定受托人）
    → 受托人接单领用（同一份样品只允许一笔生效）
    → 保管员办理土样送检登记（回执关联签认单，记录实际送样经办人）
    → 试验员开始试验时用回执核验本轮用样权限
    → 试验完成后签认单归档，保留实际受托人与授权范围

“可证且唯一”是这里的核心约束：开验时不仅要求回执存在，还要求回执背后
的签认单仍在有效状态、受托人与实际经办人一致、范围覆盖本次试验，并且
同一样品没有第二份生效的领用手续。
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from app.workflow_store import workflow_store

SIGNOFF_MODULE = "pickup_authorization"
SUBMISSION_MODULE = "sample_submission"

SIGNOFF_PENDING = "待接单"
SIGNOFF_ACCEPTED = "已接单"
SIGNOFF_COMPLETED = "已完成"
SIGNOFF_REVOKED = "已撤销"

SUBMISSION_IN_FLIGHT = "在途"
SUBMISSION_ACCEPTED = "已受理"
SUBMISSION_REJECTED = "已拒绝"
SUBMISSION_INVALID = "已失效"
SUBMISSION_COMPLETED = "已完成"

SIGNOFF_FIELDS = [
    "签认单编号", "工程编号", "工程名称", "样品编号", "用途",
    "指定受托人", "授权班组", "授权范围", "创建人", "创建时间",
    "接单时间", "领取时间", "实际受托人", "撤销时间", "撤销人",
    "完成时间", "使用试验编号", "备注说明",
]

SUBMISSION_FIELDS = [
    "送检回执编号", "工程编号", "样品编号", "用途", "签认单编号",
    "实际送样经办人", "送检班组", "授权班组", "授权范围", "登记人",
    "发送时间", "受理时间", "关联试验编号", "核对结果", "备注说明",
]

# 接口同时接受中文业务动作和常见英文写法，避免调用方因措辞不同失败。
ACCEPT_ACTIONS = {"接单", "领取", "领用", "签认", "接单领用", "签收", "accept", "pickup"}
REVOKE_ACTIONS = {"撤销", "撤销授权", "撤回", "revoke"}
COMPLETE_ACTIONS = {"完成", "确认完成", "归档", "complete"}

# 通用端点和领域端点都在线程池里执行，用同一把可重入锁串行化“接单”判定。
_locks_guard = threading.Lock()
_flow_locks: dict[tuple[str, str, str], threading.RLock] = {}


def _lock_for(project: str, sample: str, purpose: str = "") -> threading.RLock:
    # 锁粒度是“工程 + 样品”：留样是同一份实体样品，用途不同也要串行判定。
    key = (_text_norm(project), _text_norm(sample))
    with _locks_guard:
        return _flow_locks.setdefault(key, threading.RLock())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def text(value: Any) -> str:
    return _text(value)


def norm(value: Any) -> str:
    return _text_norm(value)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _text_norm(value: Any) -> str:
    return (
        _text(value)
        .casefold()
        .replace(" ", "")
        .replace("　", "")
        .replace("-", "")
        .replace("_", "")
    )


def scope_text(project: str, sample: str, purpose: str) -> str:
    return f"工程{_text(project)}/样品{_text(sample)}/用途{_text(purpose)}"


def _append_trace(row: dict[str, Any], action: str, operator: str, note: str = "") -> None:
    trace = row.setdefault("操作轨迹", [])
    item = {"时间": _now(), "动作": action, "操作人": operator}
    if note:
        item["说明"] = note
    trace.append(item)


def take(values: dict[str, Any], *names: str) -> str:
    """对外暴露的字段取值助手，兼容中英文别名。"""
    return _take(values, *names)


def _take(values: dict[str, Any], *names: str) -> str:
    for name in names:
        if name in values and _text(values.get(name)):
            return _text(values.get(name))
    return ""


def _next_no(module: str, field: str, prefix: str) -> str:
    date_part = datetime.now().strftime("%Y%m%d")
    existing = {
        _text(row.get(field)) for row in workflow_store.rows(module)
        if _text(row.get(field)).startswith(f"{prefix}-{date_part}-")
    }
    seq = 1
    while f"{prefix}-{date_part}-{seq:03d}" in existing:
        seq += 1
    return f"{prefix}-{date_part}-{seq:03d}"


def find_signoff(identifier: Any) -> dict[str, Any] | None:
    """按签认单编号或 id 查找签认单。"""
    text = _text(identifier)
    if not text:
        return None
    for row in workflow_store.rows(SIGNOFF_MODULE):
        if _text(row.get("签认单编号")) == text:
            return row
    if text.isdigit():
        return workflow_store.find(SIGNOFF_MODULE, int(text))
    for row in workflow_store.rows(SIGNOFF_MODULE):
        if _text_norm(row.get("签认单编号")) == _text_norm(text):
            return row
    return None


def find_submission(identifier: Any) -> dict[str, Any] | None:
    """按送检回执编号或 id 查找回执。"""
    text = _text(identifier)
    if not text:
        return None
    for row in workflow_store.rows(SUBMISSION_MODULE):
        if _text(row.get("送检回执编号")) == text:
            return row
    if text.isdigit():
        return workflow_store.find(SUBMISSION_MODULE, int(text))
    for row in workflow_store.rows(SUBMISSION_MODULE):
        if _text_norm(row.get("送检回执编号")) == _text_norm(text):
            return row
    return None


def _active_signoffs(project: str, sample: str, purpose: str = "",
                     exclude_id: int | None = None) -> list[dict[str, Any]]:
    """同一样品（物理留样）当前生效的领用。

    留样是同一份实体样品，因此唯一性按“工程 + 样品”判定：即使用途措辞不同，
    同一时刻也只允许一笔领用生效，避免两份签认同时把同一袋样领走。
    """
    active: list[dict[str, Any]] = []
    for row in workflow_store.rows(SIGNOFF_MODULE):
        if exclude_id is not None and int(row.get("id", 0)) == exclude_id:
            continue
        if row.get("status") != SIGNOFF_ACCEPTED:
            continue
        if (
            _text_norm(row.get("工程编号")) == _text_norm(project)
            and _text_norm(row.get("样品编号")) == _text_norm(sample)
        ):
            active.append(row)
    return active


def _purpose_matches(left: Any, right: Any) -> bool:
    """用途比对：允许“压缩复验”“压缩试验”这类同一类用途的措辞差异。"""
    a, b = _text_norm(left), _text_norm(right)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    for suffix in ("复验", "试验", "检测", "复测"):
        a = a.replace(suffix, "")
        b = b.replace(suffix, "")
    return bool(a) and a == b


def _scope_matches(row: dict[str, Any], project: str, sample: str, purpose: str) -> bool:
    return (
        _text_norm(row.get("工程编号")) == _text_norm(project)
        and _text_norm(row.get("样品编号")) == _text_norm(sample)
        and _purpose_matches(row.get("用途"), purpose)
    )


def create_signoff(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """创建代领签认单。

    创建行为本身不产生代领权限；签认单只有在指定受托人接单后才生效。
    同一份样品允许存在多张待接单签认单，但接单时只允许一笔生效。
    """
    project = _take(values, "工程编号", "项目编号", "project_id", "project")
    sample = _take(values, "样品编号", "sample_id", "sample")
    purpose = _take(values, "用途", "使用用途", "purpose")
    trustee = _take(values, "指定受托人", "受托人", "trustee", "assignee")
    missing = [
        label for label, value in (
            ("工程编号", project), ("样品编号", sample),
            ("用途", purpose), ("指定受托人", trustee),
        ) if not value
    ]
    if missing:
        return None, f"缺少必填字段：{'、'.join(missing)}"

    no = _take(values, "签认单编号", "单号", "signoff_no", "authorization_no")
    no = no or _next_no(SIGNOFF_MODULE, "签认单编号", "DJ")
    if find_signoff(no) is not None:
        return None, f"签认单编号 {no} 已存在"

    creator = _take(values, "创建人", "登记人", "保管员", "creator", "operator") or "保管员"
    row: dict[str, Any] = {
        "id": max((int(r.get("id", 0)) for r in workflow_store.rows(SIGNOFF_MODULE)), default=0) + 1,
        "status": SIGNOFF_PENDING,
        "pending": True,
        "abnormal": False,
        "签认单编号": no,
        "工程编号": project,
        "工程名称": _take(values, "工程名称", "项目名称", "project_name"),
        "样品编号": sample,
        "用途": purpose,
        "指定受托人": trustee,
        "授权班组": _take(values, "授权班组", "班组", "shift"),
        "授权范围": scope_text(project, sample, purpose),
        "创建人": creator,
        "创建时间": _now(),
        "接单时间": "",
        "领取时间": "",
        "实际受托人": "",
        "撤销时间": "",
        "撤销人": "",
        "完成时间": "",
        "使用试验编号": "",
        "备注说明": _take(values, "备注说明", "备注", "remark"),
        "操作轨迹": [
            {"时间": _now(), "动作": "创建签认单", "操作人": creator},
        ],
    }
    workflow_store.rows(SIGNOFF_MODULE).append(row)
    return row, f"代领签认单 {no} 已创建，等待指定受托人 {trustee} 接单"


def accept_signoff(entry_id: int, operator: str) -> tuple[dict[str, Any] | None, str]:
    """指定受托人接单领用。

    只有签认单上的指定受托人本人可以领取；浏览同工程记录不构成授权。
    同一样品同一用途的并发接单中，只有第一笔能生效。
    """
    row = workflow_store.find(SIGNOFF_MODULE, entry_id)
    if row is None:
        return None, f"代领签认单 {entry_id} 不存在"
    if not operator:
        return None, "接单需要提供操作人，只有指定受托人本人可以领取留样"

    project = _text(row.get("工程编号"))
    sample = _text(row.get("样品编号"))
    purpose = _text(row.get("用途"))
    with _lock_for(project, sample, purpose):
        if row.get("status") == SIGNOFF_REVOKED:
            return None, f"签认单 {row.get('签认单编号')} 已撤销，不能再接单领用"
        if row.get("status") in {SIGNOFF_ACCEPTED, SIGNOFF_COMPLETED}:
            if _text_norm(row.get("实际受托人")) == _text_norm(operator):
                return row, f"签认单 {row.get('签认单编号')} 已由 {operator} 接单"
            return None, f"签认单 {row.get('签认单编号')} 已被 {row.get('实际受托人')} 接单"
        if _text_norm(operator) != _text_norm(row.get("指定受托人")):
            return None, (
                f"操作人 {operator} 不是签认单 {row.get('签认单编号')} 的指定受托人"
                f"（{row.get('指定受托人')}），查看同工程记录不产生代领权限"
            )
        active = _active_signoffs(project, sample, exclude_id=entry_id)
        if active:
            winner = active[0]
            return None, (
                f"样品 {sample} 已有生效领用：{winner.get('签认单编号')}"
                f"（用途「{winner.get('用途')}」，受托人 {winner.get('实际受托人')}），"
                "同一份留样只能有一笔生效领用"
            )
        now = _now()
        row["status"] = SIGNOFF_ACCEPTED
        row["pending"] = True
        row["接单时间"] = now
        row["领取时间"] = now
        row["实际受托人"] = operator
        _append_trace(row, "接单领用", operator)
        return row, (
            f"签认单 {row.get('签认单编号')} 已由 {operator} 接单，"
            f"授权范围：{row.get('授权范围')}"
        )


def revoke_signoff(entry_id: int, operator: str, reason: str = "") -> tuple[dict[str, Any] | None, str]:
    """撤销一张尚未使用完的签认单。

    撤销只追加撤销时间和轨迹，不改写接单时间、实际受托人等已办事实。
    已用于试验或已完成的签认单不可撤销。
    """
    row = workflow_store.find(SIGNOFF_MODULE, entry_id)
    if row is None:
        return None, f"代领签认单 {entry_id} 不存在"
    with _lock_for(
        _text(row.get("工程编号")), _text(row.get("样品编号")), _text(row.get("用途"))
    ):
        if row.get("status") == SIGNOFF_REVOKED:
            return row, f"签认单 {row.get('签认单编号')} 已是撤销状态"
        if row.get("status") == SIGNOFF_COMPLETED or _text(row.get("使用试验编号")):
            return None, (
                f"签认单 {row.get('签认单编号')} 已用于试验 "
                f"{row.get('使用试验编号') or '（已归档）'}，事后换班不能改写已办签认"
            )
        if row.get("status") != SIGNOFF_ACCEPTED:
            return None, f"签认单 {row.get('签认单编号')} 尚未接单，无需撤销"
        row["status"] = SIGNOFF_REVOKED
        row["pending"] = False
        row["撤销时间"] = _now()
        row["撤销人"] = operator or _text(row.get("创建人"))
        _append_trace(row, "撤销授权", row["撤销人"], reason)
        return row, (
            f"签认单 {row.get('签认单编号')} 已撤销，"
            f"接单时间 {row.get('接单时间')} 和实际受托人 {row.get('实际受托人')} 保留"
        )


def complete_signoff_for_test(test_no: str) -> dict[str, Any] | None:
    """试验完成后归档对应签认单，保留实际受托人和授权范围。"""
    for row in workflow_store.rows(SIGNOFF_MODULE):
        if _text(row.get("使用试验编号")) == _text(test_no):
            if row.get("status") == SIGNOFF_ACCEPTED:
                row["status"] = SIGNOFF_COMPLETED
                row["pending"] = False
                row["完成时间"] = _now()
                _append_trace(row, "完成复验", _text(row.get("实际受托人")))
            return row
    return None


def create_submission(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """保管员办理土样送检登记，必须关联一张已接单的代领签认单。"""
    signoff_no = _take(values, "签认单编号", "代领签认单", "signoff_no", "authorization_no")
    signoff = find_signoff(signoff_no)
    if signoff is None:
        return None, f"未找到代领签认单 {signoff_no or '（未填写）'}，送检登记必须关联有效签认单"

    project = _take(values, "工程编号", "项目编号", "project_id") or _text(signoff.get("工程编号"))
    sample = _take(values, "样品编号", "sample_id") or _text(signoff.get("样品编号"))
    purpose = _take(values, "用途", "purpose") or _text(signoff.get("用途"))
    handler = _take(
        values, "实际送样经办人", "送样人", "经办人", "handler", "courier", "operator"
    )

    if signoff.get("status") != SIGNOFF_ACCEPTED:
        return None, (
            f"签认单 {signoff.get('签认单编号')} 当前状态为 {signoff.get('status')}，"
            "只有已接单的签认单可以办理送检登记"
        )
    if not _scope_matches(signoff, project, sample, purpose):
        return None, (
            f"送检登记范围（{scope_text(project, sample, purpose)}）与签认单 "
            f"{signoff.get('签认单编号')} 的授权范围（{signoff.get('授权范围')}）不一致"
        )
    if not handler:
        handler = _text(signoff.get("实际受托人"))
    if _text_norm(handler) != _text_norm(signoff.get("实际受托人")):
        return None, (
            f"实际送样经办人 {handler} 不是签认单 {signoff.get('签认单编号')} 的实际受托人 "
            f"{signoff.get('实际受托人')}，不能凭该签认单送检"
        )

    no = _take(values, "送检回执编号", "回执编号", "receipt_no") or _next_no(
        SUBMISSION_MODULE, "送检回执编号", "SJ")
    if find_submission(no) is not None:
        return None, f"送检回执编号 {no} 已存在"

    registrar = _take(values, "登记人", "保管员", "registrar", "creator") or "保管员"
    row: dict[str, Any] = {
        "id": max((int(r.get("id", 0)) for r in workflow_store.rows(SUBMISSION_MODULE)), default=0) + 1,
        "status": SUBMISSION_IN_FLIGHT,
        "pending": True,
        "abnormal": False,
        "送检回执编号": no,
        "工程编号": project,
        "样品编号": sample,
        "用途": purpose,
        "签认单编号": _text(signoff.get("签认单编号")),
        "实际送样经办人": handler,
        "送检班组": _take(values, "送检班组", "班组", "shift") or _text(signoff.get("授权班组")),
        "授权班组": _text(signoff.get("授权班组")),
        "授权范围": _text(signoff.get("授权范围")),
        "登记人": registrar,
        "发送时间": _now(),
        "受理时间": "",
        "关联试验编号": "",
        "核对结果": "",
        "备注说明": _take(values, "备注说明", "备注", "remark"),
        "操作轨迹": [
            {"时间": _now(), "动作": "送检登记", "操作人": registrar},
        ],
    }
    workflow_store.rows(SUBMISSION_MODULE).append(row)
    return row, (
        f"送检回执 {no} 已登记，关联签认单 {signoff.get('签认单编号')}，"
        f"实际送样经办人 {handler}"
    )


def _reject(reason: str, submission: dict[str, Any] | None = None,
            signoff: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "批准结果": "不批准",
        "原因": reason,
        "实际送样经办人": _text((submission or {}).get("实际送样经办人")),
        "授权范围": _text((submission or {}).get("授权范围")),
        "签认单编号": _text((submission or {}).get("签认单编号")),
        "送检回执编号": _text((submission or {}).get("送检回执编号")),
    }
    if signoff is not None:
        detail["签认状态"] = _text(signoff.get("status"))
        detail["实际受托人"] = _text(signoff.get("实际受托人"))
    detail.update(extra)
    return detail


def verify_for_test(
    *,
    test_no: str,
    sample_no: str,
    purpose: str,
    receipt_no: str,
    project_no: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    """开始试验前核验本轮用样权限，返回是否批准及实际经办人。"""
    sample = _text(sample_no)
    submission = find_submission(receipt_no)
    project = _text((submission or {}).get("工程编号"))
    purpose_key = _text((submission or {}).get("用途")) or _text(purpose)
    # 从读到写整段加锁：两个试验员同时拿同一份回执开验时只能有一笔成功。
    with _lock_for(project, sample, purpose_key):
        return _verify_locked(
            test_no=_text(test_no), sample_no=sample, purpose=_text(purpose),
            receipt_no=_text(receipt_no), project_no=_text(project_no),
            submission=submission, commit=commit,
        )


def _verify_locked(
    *,
    test_no: str,
    sample_no: str,
    purpose: str,
    receipt_no: str,
    project_no: str,
    submission: dict[str, Any] | None,
    commit: bool,
) -> dict[str, Any]:
    sample = sample_no
    if submission is None:
        return _reject(
            f"送检回执 {receipt_no or '（未提供）'} 不存在，开始复验必须凭可证的回执",
            None,
            缺少送检回执编号=True,
        )
    if _text_norm(submission.get("样品编号")) != _text_norm(sample):
        return _reject(
            f"送检回执 {submission.get('送检回执编号')} 的样品 "
            f"{submission.get('样品编号')} 与试验样品 {sample} 不一致",
            submission,
        )
    if purpose and not _purpose_matches(submission.get("用途"), purpose):
        return _reject(
            f"送检回执 {submission.get('送检回执编号')} 的用途 "
            f"「{submission.get('用途')}」不覆盖本次试验「{purpose}」",
            submission,
        )
    if submission.get("status") in {SUBMISSION_REJECTED, SUBMISSION_INVALID}:
        return _reject(
            f"送检回执 {submission.get('送检回执编号')} 已{str(submission.get('status'))}："
            f"{submission.get('核对结果')}",
            submission,
        )
    if _text(submission.get("关联试验编号")) and _text_norm(
        submission.get("关联试验编号")
    ) != _text_norm(test_no):
        return _reject(
            f"送检回执 {submission.get('送检回执编号')} 已用于试验 "
            f"{submission.get('关联试验编号')}，不能重复开验",
            submission,
        )

    signoff = find_signoff(submission.get("签认单编号"))
    if signoff is None:
        return _reject(
            f"送检回执 {submission.get('送检回执编号')} 未关联到可证的代领签认单",
            submission,
        )
    if not _scope_matches(
        signoff,
        submission.get("工程编号"), sample, submission.get("用途"),
    ):
        return _reject(
            f"签认单 {signoff.get('签认单编号')} 的授权范围与回执不一致",
            submission, signoff,
        )
    if _text_norm(submission.get("实际送样经办人")) != _text_norm(signoff.get("实际受托人")):
        return _reject(
            f"实际送样经办人 {submission.get('实际送样经办人')} 与签认单实际受托人 "
            f"{signoff.get('实际受托人')} 不一致",
            submission, signoff,
        )
    if signoff.get("status") != SIGNOFF_ACCEPTED:
        reason = (
            f"签认单 {signoff.get('签认单编号')} 当前状态为 {signoff.get('status')}，"
            "不能作为开验依据"
        )
        extra: dict[str, Any] = {}
        if signoff.get("status") == SIGNOFF_REVOKED:
            successors = _active_signoffs(
                _text(submission.get("工程编号")), sample, _text(submission.get("用途"))
            )
            if successors:
                nxt = successors[0]
                reason += (
                    f"；原班组签认已撤销，请等{_text(nxt.get('授权班组')) or '新班组'}凭 "
                    f"{nxt.get('签认单编号')} 重新办理送检"
                )
                late = [
                    s for s in workflow_store.rows(SUBMISSION_MODULE)
                    if _text_norm(s.get("签认单编号")) == _text_norm(nxt.get("签认单编号"))
                ]
                if late:
                    extra["建议送检回执编号"] = _text(late[-1].get("送检回执编号"))
                    extra["建议实际送样经办人"] = _text(late[-1].get("实际送样经办人"))
                extra["建议签认单编号"] = _text(nxt.get("签认单编号"))
                extra["可采用班组"] = _text(nxt.get("授权班组"))
            else:
                reason += "；当前没有新的有效签认，请先由保管员补发授权"
            extra["需要重新办理送检"] = True
        elif signoff.get("status") == SIGNOFF_COMPLETED:
            reason += "；该授权手续已完成归档，如需复验请重新办理"
        if commit:
            _mark_submission(submission, SUBMISSION_INVALID, "不批准", reason)
        return _reject(reason, submission, signoff, **extra)

    if _text(signoff.get("使用试验编号")) and _text_norm(
        signoff.get("使用试验编号")
    ) != _text_norm(test_no):
        return _reject(
            f"签认单 {signoff.get('签认单编号')} 已用于试验 "
            f"{signoff.get('使用试验编号')}，一份授权手续只能开一次复验",
            submission, signoff,
        )

    active = _active_signoffs(
        _text(submission.get("工程编号")), sample,
        exclude_id=int(signoff.get("id", 0)),
    )
    if active:
        winner = active[0]
        return _reject(
            f"样品 {sample} 同时存在另一笔生效领用 {winner.get('签认单编号')}"
            f"（受托人 {winner.get('实际受托人')}），授权手续不唯一",
            submission, signoff,
            冲突签认单编号=_text(winner.get("签认单编号")),
        )

    if project_no and _text_norm(project_no) != _text_norm(submission.get("工程编号")):
        return _reject(
            f"试验工程 {project_no} 与回执工程 {submission.get('工程编号')} 不一致",
            submission, signoff,
        )

    if commit:
        signoff["使用试验编号"] = test_no
        signoff["pending"] = False
        _append_trace(signoff, "用于试验", _text(signoff.get("实际受托人")), test_no)
        submission["status"] = SUBMISSION_ACCEPTED
        submission["pending"] = False
        submission["受理时间"] = _now()
        submission["关联试验编号"] = test_no
        submission["核对结果"] = "批准"
        _append_trace(submission, "开始试验核验", "试验员", test_no)

    return {
        "批准结果": "批准",
        "呈报结果": "可采用本次送检",
        "实际送样经办人": _text(submission.get("实际送样经办人")),
        "实际受托人": _text(signoff.get("实际受托人")),
        "授权范围": _text(signoff.get("授权范围")),
        "授权班组": _text(signoff.get("授权班组")),
        "采用班组": _text(signoff.get("授权班组")),
        "签认单编号": _text(signoff.get("签认单编号")),
        "送检回执编号": _text(submission.get("送检回执编号")),
        "签认状态": _text(signoff.get("status")),
        "原因": "回执、签认单、受托人与授权范围一致，授权手续可证且唯一",
        "需要重新办理送检": False,
    }


def _mark_submission(
    submission: dict[str, Any], status: str, result: str, reason: str
) -> None:
    submission["status"] = status
    submission["pending"] = status == SUBMISSION_IN_FLIGHT
    submission["核对结果"] = result
    submission["驳回原因"] = reason
    _append_trace(submission, "开始试验核验不通过", "试验员", reason)


def latest_receipt_for_sample(sample: str, purpose: str = "") -> dict[str, Any] | None:
    """返回同一样品最近登记的回执，供试验员识别新班凭据。"""
    candidates = [
        row for row in workflow_store.rows(SUBMISSION_MODULE)
        if _text_norm(row.get("样品编号")) == _text_norm(sample)
        and (not purpose or _text_norm(row.get("用途")) == _text_norm(purpose))
    ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda row: _text(row.get("发送时间")))[-1]


def list_workflow(
    module: str,
    *,
    keyword: str = "",
    status: str = "",
    filters: dict[str, str] | None = None,
    page: int = 1,
    size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    rows = list(workflow_store.rows(module))
    for field, expected in (filters or {}).items():
        if expected:
            rows = [
                row for row in rows
                if _text_norm(expected) in _text_norm(row.get(field))
            ]
    if keyword:
        needle = _text_norm(keyword)
        rows = [
            row for row in rows
            if any(needle in _text_norm(row.get(field)) for field in
                   ("签认单编号", "送检回执编号", "工程编号", "样品编号",
                    "用途", "指定受托人", "实际受托人", "实际送样经办人"))
        ]
    if status:
        rows = [row for row in rows if row.get("status") == status]
    total = len(rows)
    start = (page - 1) * size
    return rows[start:start + size], total


def signoffs_for_sample(sample: str, project: str = "", purpose: str = "") -> list[dict[str, Any]]:
    return [
        row for row in workflow_store.rows(SIGNOFF_MODULE)
        if _text_norm(row.get("样品编号")) == _text_norm(sample)
        and (not project or _text_norm(row.get("工程编号")) == _text_norm(project))
        and (not purpose or _text_norm(row.get("用途")) == _text_norm(purpose))
    ]
