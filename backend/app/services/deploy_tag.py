"""下发标签领域服务。

标签资源按节点归属：标签身份是「标签名称 + 归属节点」。
归属校验只认本服务的查找结果，策略下发（清单页与节点下发入口共用）
不允许把别的节点名下的同名标签带到目标节点。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


def _bump_version(version: str) -> str:
    """标签迁移后版本号递增，保留 v 前缀；解析不了就追加 -next。"""
    text = str(version or "v1").strip()
    if text.startswith(("v", "V")) and text[1:].isdigit():
        return f"v{int(text[1:]) + 1}"
    if text.isdigit():
        return str(int(text) + 1)
    return f"{text}-next"


class DeployTagService(BaseModuleService):
    MODULE = "deploy_tag"
    ENTITY = "下发标签"
    OPERATION_TERM = "核对"
    LIST_FIELDS = ["标签名称", "归属节点", "标签版本", "标签内容", "更新时间"]
    REQUIRED_FIELDS = ["标签名称", "归属节点"]
    STATUS_ORDER = ["待下发", "已启用", "迁移中"]
    ACTION_RULES = {"启用标签": "已启用", "标记迁移": "迁移中"}
    NEGATIVE_ACTIONS: list[str] = []

    def find_owned(self, label: str, node: str) -> dict[str, Any] | None:
        """按（标签名称, 归属节点）精确定位标签，节点名与标签名均做精确匹配。"""
        target_label = str(label or "").strip().casefold()
        target_node = str(node or "").strip()
        if not target_label or not target_node:
            return None
        for row in self.list_owned(node):
            if str(row.get("标签名称", "")).strip().casefold() == target_label:
                return row
        return None

    def list_owned(self, node: str) -> list[dict[str, Any]]:
        """只返回指定节点名下的标签；节点名精确相等，east 不会带出 west 的资源。

        节点上同名标签以最新版本为准（迁移产生的旧归属行保留为历史，
        不在归属视图重复出现）；版本号无法比较时退回取更大的 id。
        """
        target_node = str(node or "").strip()
        rows = [
            row for row in self.list_entries(page=1, size=1_000_000)[0]
            if str(row.get("归属节点", "")).strip() == target_node
        ]
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            label = str(row.get("标签名称", "")).strip().casefold()
            current = latest.get(label)
            if current is None or self._is_newer(row, current):
                latest[label] = row
        return list(latest.values())

    @staticmethod
    def _is_newer(candidate: dict[str, Any], baseline: dict[str, Any]) -> bool:
        def version_rank(row: dict[str, Any]) -> tuple[int, int]:
            text = str(row.get("标签版本", "")).strip()
            if text.startswith(("v", "V")) and text[1:].isdigit():
                return int(text[1:]), int(row.get("id", 0))
            if text.isdigit():
                return int(text), int(row.get("id", 0))
            return -1, int(row.get("id", 0))
        return version_rank(candidate) > version_rank(baseline)

    def owner_node_of_label(self, label: str) -> str | None:
        """标签当前归属在哪个节点；迁移后以最新归属为准（同名只应有一个节点命中）。"""
        target_label = str(label or "").strip().casefold()
        for row in self.list_entries(page=1, size=1_000_000)[0]:
            if str(row.get("标签名称", "")).strip().casefold() == target_label:
                return str(row.get("归属节点", "")).strip()
        return None

    def transfer_tag(self, label: str, from_node: str, target_node: str) -> tuple[dict[str, Any] | None, str]:
        """把标签从源节点迁到目标节点。

        标签身份按（名称, 归属节点）精确核对：找不到源标签、目标节点与源节点
        相同时拒绝。迁移成功后标签归属、版本、状态与时间同步更新。
        """
        tag = self.find_owned(label, from_node)
        if tag is None:
            return None, f"标签「{label}」当前不属于节点 {from_node}，归属变更未执行"
        target_node = str(target_node or "").strip()
        if not target_node:
            return None, "目标节点不能为空"
        if target_node == str(tag.get("归属节点", "")).strip():
            return None, f"标签「{label}」已归属节点 {target_node}，无需迁移"
        tag["归属节点"] = target_node
        tag["标签版本"] = _bump_version(str(tag.get("标签版本", "v1")))
        tag["status"] = "迁移中"
        tag["pending"] = True
        return tag, f"标签「{label}」已由 {from_node} 迁移到 {target_node}"
