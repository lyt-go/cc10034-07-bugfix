"""策略下发链路测试：节点精确筛选、服务端归属核对、预览/确认/复核、回执隔离。

覆盖题目场景：
- 查 east 不能带出其他节点的资源（子串筛选 bug 回归）；
- 发往 east 的策略不能携带 west.sample；同一请求允许多项互不依赖的标签；
- 预览后把 east.sample 迁到 west，再确认原清单：sample 终止、public 可继续追踪；
- 未迁移项可立即生效或回到复核，已启用标签只能从节点启用结果核对；
- 一个下发回执只绑定一次归属核对，不混合两次检查结果。
"""
from __future__ import annotations

import pytest

from app.services import DeployPolicyService, DeployTagService
from app.store import store


@pytest.fixture
def service() -> DeployPolicyService:
    policy = DeployPolicyService()
    policy.reset_runtime()
    # 每个用例前把标签表整体重建为种子状态，避免全局仓库在迁移后残留同名行。
    tags = store.rows("deploy_tag")
    tags.clear()
    tags.extend([
        {"id": 1, "status": "待下发", "pending": True, "abnormal": False,
         "标签名称": "sample", "归属节点": "east", "标签版本": "v1",
         "标签内容": "样本数据访问策略标签", "更新时间": "2026-11-20 09:00"},
        {"id": 2, "status": "待下发", "pending": True, "abnormal": False,
         "标签名称": "public", "归属节点": "east", "标签版本": "v1",
         "标签内容": "公共资源开放策略标签", "更新时间": "2026-11-20 09:05"},
        {"id": 3, "status": "待下发", "pending": True, "abnormal": False,
         "标签名称": "sample", "归属节点": "west", "标签版本": "v1",
         "标签内容": "西部样本数据访问策略标签", "更新时间": "2026-11-20 09:10"},
        {"id": 4, "status": "待下发", "pending": True, "abnormal": False,
         "标签名称": "audit", "归属节点": "west", "标签版本": "v1",
         "标签内容": "审计日志采集策略标签", "更新时间": "2026-11-20 09:15"},
    ])
    # 策略清单补充一个名称含 east 的“干扰节点”，用于回归子串筛选 bug。
    policy_rows = store.rows("deploy_policy")
    if not any(row.get("目标节点") == "east-dr" for row in policy_rows):
        policy_rows.append({
            "id": max(int(r.get("id", 0)) for r in policy_rows) + 1,
            "status": "待下发", "pending": True, "abnormal": False,
            "分发编号": "DEPL-DR", "策略内容": "east 灾备节点干扰数据",
            "目标节点": "east-dr", "下发状态": "待队列", "生效时间": "2026-11-26",
            "冲突策略": "无", "回滚版本": "无", "操作时间": "2026-11-26",
        })
    return policy


# ================================================================
# 1. 目标节点精确筛选（清单页面与节点下发入口共用同一份实现）
# ================================================================

class TestNodeExactFilter:
    def test_filter_east_excludes_other_nodes(self, service: DeployPolicyService):
        items, total = service.list_entries(filters={"目标节点": "east"})
        assert total >= 1
        assert all(row["目标节点"] == "east" for row in items)
        # 子串匹配会把 east-dr 带出来，精确匹配不允许。
        assert all(row["目标节点"] != "east-dr" for row in items)

    def test_filter_west_does_not_match_east(self, service: DeployPolicyService):
        items, _ = service.list_entries(filters={"目标节点": "west"})
        assert items, "west 节点应有种子清单"
        assert all(row["目标节点"] == "west" for row in items)

    def test_tag_ownership_lookup_is_exact(self):
        tags = DeployTagService()
        assert tags.find_owned("sample", "east") is not None
        assert tags.find_owned("sample", "west") is not None
        # 不存在的归属组合必须查不到，不能用子串模糊命中。
        assert tags.find_owned("sample", "eas") is None
        assert tags.find_owned("public", "west") is None
        east_tags = {t["标签名称"] for t in tags.list_owned("east")}
        assert east_tags == {"sample", "public"}
        west_tags = {t["标签名称"] for t in tags.list_owned("west")}
        assert west_tags == {"sample", "audit"}


# ================================================================
# 2. 归属核对与节点覆盖单
# ================================================================

class TestOwnershipCheck:
    def test_east_cannot_carry_west_sample(self, service: DeployPolicyService):
        result = service.preview_deploy("east", ["sample"])
        assert result["ok"] is True
        check = result["preview"]["check"]
        assert check["all_matched"] is True  # east 自己有 sample
        # 直接核对一个 east 没有的标签名：必须判为归属冲突并指出真实归属。
        check2 = service._check_ownership("east", ["audit"])
        assert check2["all_matched"] is False
        assert check2["conflict_labels"] == ["audit"]
        assert check2["items"][0]["owner_node"] == "west"

    def test_preview_returns_node_coverage_sheet(self, service: DeployPolicyService):
        result = service.preview_deploy("east", ["sample", "public"])
        preview = result["preview"]
        coverage = preview["coverage"]
        assert coverage["node"] == "east"
        assert {t["label"] for t in coverage["owned_tags"]} == {"sample", "public"}
        assert coverage["enabled_count"] == 0
        assert set(coverage["deployable_labels"]) == {"sample", "public"}
        check = preview["check"]
        assert check["all_matched"] is True
        assert len(check["items"]) == 2  # 同一请求允许多项互不依赖的标签

    def test_preview_does_not_mutate_resources(self, service: DeployPolicyService):
        service.preview_deploy("east", ["sample", "public"])
        tags = DeployTagService()
        assert tags.find_owned("sample", "east")["status"] == "待下发"
        assert service.node_coverage("east")["enabled_count"] == 0


# ================================================================
# 3. 完整场景：预览 → 迁移 → 确认原清单 → 追踪未迁移项
# ================================================================

class TestPreviewTransferConfirm:
    def test_full_conflict_scenario(self, service: DeployPolicyService):
        # 1) 给 east 准备 sample 和 public，给 west 另放同名 sample（种子已就绪）。
        preview = service.preview_deploy("east", ["sample", "public"])["preview"]
        assert preview["check"]["all_matched"] is True

        # 2) 预览后把 east 的 sample 改到 west。
        moved = service.transfer_tag("sample", "east", "west")
        assert moved["ok"] is True
        tags = DeployTagService()
        assert tags.find_owned("sample", "east") is None
        west_sample = tags.find_owned("sample", "west")
        assert west_sample is not None
        assert west_sample["标签版本"] == "v2"  # 迁移后版本递增

        # 3) 确认原清单：sample 已迁走、public 归属未变，全部进入复核队列，
        #    且没有任何标签在 east 启用。
        confirm = service.confirm_deploy(preview["preview_id"])
        assert confirm["ok"] is False
        receipt = confirm["receipt"]
        assert receipt["result"] == "冲突"
        statuses = {p["label"]: p["status"] for p in confirm["pending"]}
        assert statuses == {"sample": service.PENDING_MIGRATED,
                            "public": service.PENDING_REVIEW}
        assert service.node_coverage("east")["enabled_count"] == 0

        # 4) 已迁走的 sample 不能在 east 立即生效。
        sample_key = "east::sample"
        rejected = service.resolve_pending(sample_key, "立即生效")
        assert rejected["ok"] is False
        assert service.pending[sample_key]["status"] == service.PENDING_MIGRATED
        assert service.node_coverage("east")["enabled_count"] == 0

        # 5) 未迁移的 public 可以立即生效；生效后只能从节点启用结果核对。
        public_key = "east::public"
        resolved = service.resolve_pending(public_key, "立即生效")
        assert resolved["ok"] is True
        coverage = service.node_coverage("east")
        enabled_labels = [r["label"] for r in coverage["enabled"]]
        assert enabled_labels == ["public"]
        assert "sample" not in enabled_labels  # west.sample 绝不进入 east 启用结果
        assert service.pending[public_key]["status"] == service.PENDING_EFFECTIVE

    def test_unmigrated_item_can_go_back_to_review(self, service: DeployPolicyService):
        preview = service.preview_deploy("east", ["sample", "public"])["preview"]
        service.transfer_tag("sample", "east", "west")
        service.confirm_deploy(preview["preview_id"])

        back = service.resolve_pending("east::public", "回到复核")
        assert back["ok"] is True
        assert service.pending["east::public"]["status"] == service.PENDING_REVIEW
        # 回到复核不产生启用结果。
        assert service.node_coverage("east")["enabled_count"] == 0
        # 之后仍可再判立即生效。
        again = service.resolve_pending("east::public", "立即生效")
        assert again["ok"] is True
        assert [r["label"] for r in service.node_coverage("east")["enabled"]] == ["public"]

    def test_happy_path_enables_all_labels(self, service: DeployPolicyService):
        preview = service.preview_deploy("east", ["sample", "public"])["preview"]
        confirm = service.confirm_deploy(preview["preview_id"])
        assert confirm["ok"] is True
        enabled = sorted(r["label"] for r in confirm["enabled"])
        assert enabled == ["public", "sample"]
        coverage = service.node_coverage("east")
        assert coverage["enabled_count"] == 2
        assert coverage["deployable_labels"] == []
        # 标签资源状态同步为已启用。
        tags = DeployTagService()
        assert tags.find_owned("sample", "east")["status"] == "已启用"
        assert tags.find_owned("public", "east")["status"] == "已启用"


# ================================================================
# 4. 回执隔离：一份回执只绑定一次归属核对
# ================================================================

class TestReceiptIsolation:
    def test_each_receipt_binds_single_check(self, service: DeployPolicyService):
        preview = service.preview_deploy("east", ["sample", "public"])["preview"]
        service.transfer_tag("sample", "east", "west")
        conflict = service.confirm_deploy(preview["preview_id"])
        conflict_receipt = conflict["receipt"]
        # 回执内所有条目共用同一个 check_id，一份回执不混合两次核对。
        receipt_check_ids = {item["label"]: conflict_receipt["check_id"]
                             for item in conflict_receipt["items"]}
        assert len(receipt_check_ids) == 2
        assert {conflict_receipt["check_id"]} == {
            service.pending[f"east::{label}"]["check_id"]
            for label in ("sample", "public")
        }

        # 复核 public 立即生效会产生新的核对与新的回执，不与冲突回执混合。
        resolved = service.resolve_pending("east::public", "立即生效")
        effect_receipt = resolved["receipt"]
        assert effect_receipt["receipt_id"] != conflict_receipt["receipt_id"]
        assert effect_receipt["check_id"] != conflict_receipt["check_id"]
        assert effect_receipt["labels"] == ["public"]
        assert effect_receipt["result"] == "通过"

        # 已迁走项再次操作：直接拒绝且不产生新的核对/回执，保持回执集合不变。
        receipts_before = len(service.list_receipts())
        rejected = service.resolve_pending("east::sample", "立即生效")
        assert rejected["ok"] is False
        assert "receipt" not in rejected
        assert len(service.list_receipts()) == receipts_before

        receipts = service.list_receipts()
        ids = [r["receipt_id"] for r in receipts]
        assert len(ids) == len(set(ids))
        # 每份回执只绑定一个 check_id（回执内条目共享，回执之间互不相同）。
        for receipt in receipts:
            assert all(item is not None for item in receipt["items"])
        # 更直接的隔离断言：两份回执的 check_id 互不相同。
        assert effect_receipt["check_id"] != conflict_receipt["check_id"]
        assert effect_receipt["receipt_id"] != conflict_receipt["receipt_id"]
        # public 的启用记录必须指向“通过”回执，不能挂到冲突回执上。
        public_enabled = service.node_coverage("east")["enabled"][0]
        assert public_enabled["receipt_id"] == effect_receipt["receipt_id"]
        assert public_enabled["check_id"] == effect_receipt["check_id"]

    def test_preview_cannot_confirm_twice(self, service: DeployPolicyService):
        preview = service.preview_deploy("east", ["public"])["preview"]
        first = service.confirm_deploy(preview["preview_id"])
        assert first["ok"] is True
        second = service.confirm_deploy(preview["preview_id"])
        assert second["ok"] is False
        assert "重复下发" in second["message"]
        # 不会产生第二条启用记录。
        assert service.node_coverage("east")["enabled_count"] == 1

    def test_unknown_preview_rejected(self, service: DeployPolicyService):
        result = service.confirm_deploy("PRV-NOT-EXIST")
        assert result["ok"] is False


# ================================================================
# 5. 归属变更与入参约束
# ================================================================

class TestTransferAndValidation:
    def test_transfer_requires_current_ownership(self, service: DeployPolicyService):
        # audit 只属于 west，从 east 迁走必须被服务端拒绝。
        result = service.transfer_tag("audit", "east", "west")
        assert result["ok"] is False
        # audit 仍在 west。
        assert DeployTagService().find_owned("audit", "west") is not None
        assert DeployTagService().find_owned("audit", "east") is None

    def test_transfer_to_same_node_rejected(self, service: DeployPolicyService):
        result = service.transfer_tag("sample", "east", "east")
        assert result["ok"] is False

    def test_preview_requires_node_and_labels(self, service: DeployPolicyService):
        assert service.preview_deploy("", ["sample"])["ok"] is False
        assert service.preview_deploy("east", [])["ok"] is False
        assert service.preview_deploy("east", ["  "])["ok"] is False

    def test_transfer_removes_enabled_result_on_source_node(self, service: DeployPolicyService):
        preview = service.preview_deploy("east", ["sample"])["preview"]
        service.confirm_deploy(preview["preview_id"])
        assert service.node_coverage("east")["enabled_count"] == 1
        service.transfer_tag("sample", "east", "west")
        assert service.node_coverage("east")["enabled_count"] == 0
        # west 不会因为迁移自动启用。
        assert service.node_coverage("west")["enabled_count"] == 0

    def test_duplicate_labels_in_request_collapsed(self, service: DeployPolicyService):
        result = service.preview_deploy("east", ["sample", "sample", "public"])
        assert result["preview"]["labels"] == ["sample", "public"]
