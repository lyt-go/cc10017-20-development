"""复验留样代领签认、送检回执与开始试验核验的流程测试。"""
from __future__ import annotations

import copy
import threading

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import pickup_flow
from app.store import store
from app.workflow_store import workflow_store

client = TestClient(app)


@pytest.fixture(autouse=True)
def _restore_stores():
    # 默认从空白手续台账开始，避免示例场景里的晚班有效签认干扰判定；
    # 同时快照主仓库，保证试验记录状态在用例之间互不影响。
    baseline = copy.deepcopy(store._tables)
    workflow_store.clear()
    pickup_flow._flow_locks.clear()
    yield
    store._tables = copy.deepcopy(baseline)
    workflow_store.reset()
    pickup_flow._flow_locks.clear()


def _create_signoff(**overrides):
    values = {
        "工程编号": "PROJ-0001",
        "工程名称": "滨海新城A区岩土工程勘察",
        "样品编号": "FY-A1-01",
        "用途": "压缩复验",
        "指定受托人": "赵技师",
        "授权班组": "早班",
        "创建人": "保管员甲",
    }
    values.update(overrides)
    return client.post("/api/pickup_authorization", json={"values": values})


def _create_submission(signoff_no, operator="保管员甲", handler=None):
    values = {"签认单编号": signoff_no, "登记人": operator}
    if handler:
        values["实际送样经办人"] = handler
    return client.post("/api/sample_submission", json={"values": values})


def _start_test(receipt_no, test_id=6):
    return client.post(
        f"/api/lab_test/{test_id}/actions",
        json={"action": "开始试验", "values": {"送检回执编号": receipt_no}},
    )


class TestSignoffCreationAndAcceptance:
    def test_creation_does_not_grant_pickup(self):
        created = _create_signoff().json()
        assert created["ok"] is True
        assert created["entry"]["status"] == "待接单"
        assert created["entry"]["实际受托人"] == ""
        # 查看同工程记录不会产生代领权限
        listing = client.get("/api/pickup_authorization?工程编号=PROJ-0001").json()
        assert listing["total"] == 1
        # 未接单前即使指定受托人本人也不能凭单送检或开验
        submit = _create_submission(created["entry"]["签认单编号"], handler="赵技师").json()
        assert submit["ok"] is False
        assert "只有已接单" in submit["message"]

    def test_only_designated_trustee_can_accept(self):
        signoff = _create_signoff().json()["entry"]
        response = client.post(
            f"/api/pickup_authorization/{signoff['id']}/actions",
            json={"action": "接单领用", "operator": "钱技师"},
        )
        assert response.json()["ok"] is False
        assert "不是签认单" in response.json()["message"]

        accepted = client.post(
            f"/api/pickup_authorization/{signoff['id']}/actions",
            json={"action": "接单领用", "operator": "赵技师"},
        ).json()
        assert accepted["ok"] is True
        assert accepted["entry"]["实际受托人"] == "赵技师"
        assert accepted["entry"]["status"] == "已接单"

    def test_scope_is_limited_to_project_sample_purpose(self):
        signoff = _create_signoff().json()["entry"]
        client.post(
            f"/api/pickup_authorization/{signoff['id']}/actions",
            json={"action": "接单领用", "operator": "赵技师"},
        )
        # 同一受托人、同一样品但工程不同，不能凭这张签认单登记送检
        response = client.post("/api/sample_submission", json={"values": {
            "签认单编号": signoff["签认单编号"],
            "工程编号": "PROJ-0002",
            "实际送样经办人": "赵技师",
        }})
        assert response.json()["ok"] is False
        assert "授权范围" in response.json()["message"]

    def test_concurrent_accept_only_one_effective(self):
        signoff = _create_signoff().json()["entry"]
        first = _create_signoff(指定受托人="孙技师", 授权班组="晚班").json()["entry"]
        results: list[bool] = []
        barrier = threading.Barrier(2)

        def worker(entry_id: int, operator: str) -> None:
            barrier.wait()
            response = client.post(
                f"/api/pickup_authorization/{entry_id}/actions",
                json={"action": "接单领用", "operator": operator},
            )
            results.append(response.json()["ok"])

        threads = [
            threading.Thread(target=worker, args=(signoff["id"], "赵技师")),
            threading.Thread(target=worker, args=(first["id"], "孙技师")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert sorted(results) == [False, True]
        effective = [
            row for row in workflow_store.rows("pickup_authorization")
            if row["样品编号"] == "FY-A1-01"
            and row["用途"] == "压缩复验"
            and row["status"] == "已接单"
        ]
        assert len(effective) == 1


class TestSubmissionAndRetestStart:
    def _accepted_signoff(self, **overrides):
        signoff = _create_signoff(**overrides).json()["entry"]
        client.post(
            f"/api/pickup_authorization/{signoff['id']}/actions",
            json={"action": "接单领用", "operator": overrides.get("指定受托人", "赵技师")},
        )
        return workflow_store.find("pickup_authorization", signoff["id"])

    def test_submission_requires_accepted_signoff(self):
        pending = _create_signoff().json()["entry"]
        response = _create_submission(pending["签认单编号"], handler="赵技师")
        assert response.json()["ok"] is False
        assert "只有已接单" in response.json()["message"]

    def test_submission_operator_must_be_trustee(self):
        signoff = self._accepted_signoff()
        response = _create_submission(signoff["签认单编号"], handler="钱技师")
        assert response.json()["ok"] is False
        assert "实际受托人" in response.json()["message"]

    def test_submission_records_trustee_and_scope(self):
        signoff = self._accepted_signoff()
        response = _create_submission(signoff["签认单编号"], handler="赵技师").json()
        assert response["ok"] is True
        entry = response["entry"]
        assert entry["签认单编号"] == signoff["签认单编号"]
        assert entry["实际送样经办人"] == "赵技师"
        assert entry["授权范围"] == "工程PROJ-0001/样品FY-A1-01/用途压缩复验"
        assert entry["status"] == "在途"

    def test_start_approved_with_matching_receipt(self):
        signoff = self._accepted_signoff()
        receipt = _create_submission(signoff["签认单编号"], handler="赵技师").json()["entry"]
        result = _start_test(receipt["送检回执编号"]).json()
        assert result["ok"] is True
        assert result["verification"]["批准结果"] == "批准"
        assert result["verification"]["实际送样经办人"] == "赵技师"
        assert result["verification"]["实际受托人"] == "赵技师"
        assert result["verification"]["授权范围"] == signoff["授权范围"]

    def test_start_without_receipt_rejected_for_retest_sample(self):
        result = _start_test("").json()
        assert result["ok"] is False
        assert "必须提供送检回执" in result["verification"]["原因"]

    def test_unknown_receipt_cannot_open_test(self):
        result = _start_test("SJ-NOT-EXIST").json()
        assert result["ok"] is False
        assert "不存在" in result["verification"]["原因"]

    def test_revoked_signoff_cannot_be_used(self):
        signoff = self._accepted_signoff()
        receipt = _create_submission(signoff["签认单编号"], handler="赵技师").json()["entry"]
        client.post(
            f"/api/pickup_authorization/{signoff['id']}/actions",
            json={"action": "撤销授权", "operator": "保管员甲", "remark": "临时改班"},
        )
        result = _start_test(receipt["送检回执编号"]).json()
        assert result["ok"] is False
        assert result["verification"]["批准结果"] == "不批准"
        assert "已撤销" in result["verification"]["原因"]
        # 撤销不改写已办的接单事实
        assert signoff["接单时间"] != ""
        assert signoff["实际受托人"] == "赵技师"
        assert signoff["撤销时间"] != ""

    def test_completed_signoff_retains_trustee_and_rejects_revoke(self):
        signoff = self._accepted_signoff()
        receipt = _create_submission(signoff["签认单编号"], handler="赵技师").json()["entry"]
        assert _start_test(receipt["送检回执编号"]).json()["ok"] is True
        submitted = client.post(
            "/api/lab_test/6/actions", json={"action": "提交报告"}
        ).json()
        assert submitted["ok"] is True
        assert submitted["entry"]["实际受托人"] == "赵技师"
        assert submitted["entry"]["授权范围"] == signoff["授权范围"]
        assert signoff["status"] == "已完成"

        revoke = client.post(
            f"/api/pickup_authorization/{signoff['id']}/actions",
            json={"action": "撤销授权", "operator": "保管员甲"},
        ).json()
        assert revoke["ok"] is False
        assert "不能改写已办签认" in revoke["message"]

    def test_same_receipt_cannot_open_two_tests(self):
        signoff = self._accepted_signoff()
        receipt = _create_submission(signoff["签认单编号"], handler="赵技师").json()["entry"]
        assert _start_test(receipt["送检回执编号"]).json()["ok"] is True
        second = _start_test(receipt["送检回执编号"]).json()
        assert second["ok"] is False


class TestShiftHandoverScenario:
    """换班场景：早班签认撤销、送检在途；晚班持同范围新授权。"""

    @pytest.fixture(autouse=True)
    def _seed_scenario(self):
        workflow_store.reset()

    def test_early_shift_receipt_rejected_late_shift_accepted(self):
        early = _start_test("SJ-20261128-001").json()
        assert early["ok"] is False
        assert early["verification"]["实际送样经办人"] == "赵技师"
        assert early["verification"]["签认状态"] == "已撤销"
        assert early["verification"]["需要重新办理送检"] is True
        assert early["verification"]["建议送检回执编号"] == "SJ-20261128-002"

        late = _start_test("SJ-20261128-002").json()
        assert late["ok"] is True
        assert late["verification"]["实际送样经办人"] == "孙技师"
        assert late["verification"]["实际受托人"] == "孙技师"
        assert late["verification"]["采用班组"] == "晚班"
        assert late["verification"]["签认单编号"] == "DJ-20261128-002"

    def test_worksheet_shows_single_effective_signoff(self):
        worksheet = client.get(
            "/api/pickup-flow/worksheet?sample_no=FY-A1-01"
        ).json()
        assert worksheet["effective_signoff_count"] == 1
        assert worksheet["sample_no"] == "FY-A1-01"
        statuses = {row["签认单编号"]: row["status"] for row in worksheet["signoffs"]}
        assert statuses["DJ-20261128-001"] == "已撤销"
        assert statuses["DJ-20261128-002"] == "已接单"


class TestSoilSampleSubmission:
    """保管员从土样采集模块办理送检登记，同样必须挂到代领签认单。"""

    def test_retest_sample_submission_requires_signoff(self):
        result = client.post(
            "/api/soil_sample/6/actions", json={"action": "送检登记", "values": {}}
        ).json()
        assert result["ok"] is False
        assert "必须关联代领签认单" in result["message"]

    def test_submission_creates_receipt_linked_to_signoff(self):
        signoff = _create_signoff().json()["entry"]
        client.post(
            f"/api/pickup_authorization/{signoff['id']}/actions",
            json={"action": "接单领用", "operator": "赵技师"},
        )
        result = client.post("/api/soil_sample/6/actions", json={
            "action": "送检登记",
            "values": {"签认单编号": signoff["签认单编号"], "用途": "压缩复验"},
        }).json()
        assert result["ok"] is True
        assert result["entry"]["status"] == "已送检"
        assert result["entry"]["代领签认单编号"] == signoff["签认单编号"]
        receipt_no = result["entry"]["送检回执编号"]
        assert receipt_no

        started = _start_test(receipt_no).json()
        assert started["ok"] is True
        assert started["verification"]["实际送样经办人"] == "赵技师"
