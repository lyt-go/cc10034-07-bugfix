"""策略下发领域服务。

修复点：
1. 目标节点筛选改为精确匹配（基类是子串包含，查 east 会把 east-dr、west-east
   之类节点的记录一起带出来），清单页面与节点下发入口共用同一套筛选。
2. 标签归属由服务端核对：下发身份是「标签名称 + 归属节点」，发往 east 的
   策略不能携带 west.sample；清单页面和节点下发入口走同一个核对方法。
3. 预览只产出「节点覆盖单」，确认下发时重新核对归属：归属未变的项立即生效，
   被迁走的项回到复核队列；页面可继续追踪未迁移项的后续处理。
4. 已启用标签一律以节点启用结果（node_coverage.enabled）为准核对。
5. 一次归属核对对应一个 check_id、一份回执；回执之间不混合两次核对结果。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.deploy_tag import DeployTagService


class DeployPolicyService(BaseModuleService):
    MODULE = "deploy_policy"
    ENTITY = "策略分发"
    OPERATION_TERM = "校验"
    LIST_FIELDS = ["分发编号", "策略内容", "目标节点", "下发状态", "生效时间", "冲突策略", "回滚版本", "操作时间"]
    REQUIRED_FIELDS = ["分发编号", "策略内容", "目标节点"]
    STATUS_ORDER = ["待下发", "已生效", "冲突待处理", "已回滚"]
    ACTION_RULES = {"下发策略": "已生效", "标记冲突": "冲突待处理", "回滚策略": "已回滚"}
    NEGATIVE_ACTIONS = ["回滚策略"]

    # 复核队列里每项标签的处理状态
    PENDING_REVIEW = "待复核"
    PENDING_EFFECTIVE = "已生效"
    PENDING_MIGRATED = "已迁移"

    def __init__(self) -> None:
        # 标签归属以 deploy_tag 资源为唯一事实来源。
        self.tags = DeployTagService()
        # 运行期单据：预览单、下发回执、节点启用结果、复核队列。
        self.previews: dict[str, dict[str, Any]] = {}
        self.receipts: dict[str, dict[str, Any]] = {}
        self.enabled_by_node: dict[str, list[dict[str, Any]]] = {}
        self.pending: dict[str, dict[str, Any]] = {}
        self._seq = 0

    def reset_runtime(self) -> None:
        """清空运行期单据，供测试隔离；不影响种子表里的策略与标签资源。"""
        self.previews.clear()
        self.receipts.clear()
        self.enabled_by_node.clear()
        self.pending.clear()
        self._seq = 0

    # ————————————————————————————————————————————
    # 清单页面 / 节点下发入口共用：目标节点精确筛选
    # ————————————————————————————————————————————
    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        filters = dict(filters or {})
        exact_node = str(filters.pop("目标节点", "")).strip()
        # 先在完整数据集上做其余筛选与分页，再对目标节点做精确等值匹配，
        # 避免子串匹配把其他节点（如 east-dr、west-east）的资源带出来。
        rows, _ = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
        if exact_node:
            rows = [row for row in rows if str(row.get("目标节点", "")).strip() == exact_node]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    # ————————————————————————————————————————————
    # 服务端归属核对：清单页面和节点下发入口的唯一核对实现
    # ————————————————————————————————————————————
    def _check_ownership(self, node: str, labels: list[str]) -> dict[str, Any]:
        """一次归属核对生成一个 check_id，逐项判定标签是否属于目标节点。"""
        self._seq += 1
        check_id = f"CHK-{datetime.now():%Y%m%d%H%M%S}-{self._seq:04d}"
        items: list[dict[str, Any]] = []
        for label in labels:
            tag = self.tags.find_owned(label, node)
            if tag is not None:
                items.append({
                    "label": label,
                    "owned_by_node": True,
                    "status": "归属一致",
                    "owner_node": node,
                    "version": tag.get("标签版本", ""),
                })
            else:
                items.append({
                    "label": label,
                    "owned_by_node": False,
                    "status": "归属冲突",
                    "owner_node": self.tags.owner_node_of_label(label),
                    "version": "",
                })
        return {
            "check_id": check_id,
            "checked_at": self._now(),
            "node": node,
            "items": items,
            "matched_labels": [i["label"] for i in items if i["owned_by_node"]],
            "conflict_labels": [i["label"] for i in items if not i["owned_by_node"]],
            "all_matched": all(i["owned_by_node"] for i in items),
        }

    # ————————————————————————————————————————————
    # 预览：返回这次实际能下发的节点覆盖单（不改动任何资源）
    # ————————————————————————————————————————————
    def preview_deploy(self, node: str, labels: list[str]) -> dict[str, Any]:
        node = str(node or "").strip()
        clean_labels = list(dict.fromkeys(str(label).strip() for label in labels if str(label).strip()))
        if not node:
            return {"ok": False, "message": "目标节点不能为空"}
        if not clean_labels:
            return {"ok": False, "message": "至少选择一项标签"}
        check = self._check_ownership(node, clean_labels)
        self._seq += 1
        preview_id = f"PRV-{datetime.now():%Y%m%d%H%M%S}-{self._seq:04d}"
        preview = {
            "preview_id": preview_id,
            "created_at": self._now(),
            "node": node,
            "labels": clean_labels,
            "check": check,
            "coverage": self.node_coverage(node),
            "confirmed": False,
        }
        self.previews[preview_id] = preview
        return {"ok": True, "message": "预览已生成，确认前请核对节点覆盖单", "preview": preview}

    # ————————————————————————————————————————————
    # 确认下发：重新核对归属，未迁移项立即生效，迁走项进入复核队列
    # ————————————————————————————————————————————
    def confirm_deploy(self, preview_id: str) -> dict[str, Any]:
        preview = self.previews.get(str(preview_id or "").strip())
        if preview is None:
            return {"ok": False, "message": f"预览单 {preview_id} 不存在或已失效，请重新预览"}
        if preview["confirmed"]:
            return {"ok": False, "message": f"预览单 {preview_id} 已确认，不能重复下发，请重新预览"}

        node = preview["node"]
        labels = list(preview["labels"])
        # 确认时重新做一次归属核对：预览之后标签可能已被迁走。
        check = self._check_ownership(node, labels)
        receipt_id = self._new_receipt_id()
        now = self._now()

        if not check["all_matched"]:
            # 有标签在确认前迁走：本回执只承载这一次核对的结果，未迁移项不允许
            # 在同一份回执里混作“已生效”。请求中的每一项都进入复核队列，
            # 页面可继续追踪：迁走项终止处理，未迁移项可立即生效或回到复核。
            review_items: list[dict[str, Any]] = []
            migrated: list[dict[str, Any]] = []
            for item in check["items"]:
                key = self._key(node, item["label"])
                if item["owned_by_node"]:
                    status = self.PENDING_REVIEW
                    detail = "同批存在归属冲突，本项归属未变，等待立即生效或回到复核"
                else:
                    status = self.PENDING_MIGRATED
                    detail = f"标签已迁移到节点 {item['owner_node'] or '未知'}，原清单终止"
                self.pending[key] = {
                    "key": key,
                    "node": node,
                    "label": item["label"],
                    "status": status,
                    "detail": detail,
                    "check_id": check["check_id"],
                    "receipt_id": receipt_id,
                    "preview_id": preview["preview_id"],
                    "updated_at": now,
                }
                review_items.append(self.pending[key])
                if not item["owned_by_node"]:
                    migrated.append({
                        "label": item["label"],
                        "owner_node": item["owner_node"],
                        "pending_key": key,
                    })
            receipt = self._build_receipt(receipt_id, check, preview, "冲突", now, migrated=migrated)
            self.receipts[receipt_id] = receipt
            preview["confirmed"] = True
            return {
                "ok": False,
                "message": "归属核对未全部通过：全部标签进入复核队列，未产生任何启用结果",
                "receipt": receipt,
                "pending": review_items,
                "coverage": self.node_coverage(node),
            }

        # 全部归属一致：一次核对、一份回执，逐项写入节点启用结果。
        enabled: list[dict[str, Any]] = []
        node_enabled = self.enabled_by_node.setdefault(node, [])
        for item in check["items"]:
            tag = self.tags.find_owned(item["label"], node)
            version = str(tag.get("标签版本", "")) if tag else str(item.get("version", ""))
            record = {
                "label": item["label"],
                "version": version,
                "enabled_at": now,
                "check_id": check["check_id"],
                "receipt_id": receipt_id,
            }
            # 同节点同名标签以最新一次启用为准（覆盖旧启用记录）。
            node_enabled[:] = [r for r in node_enabled if r["label"] != item["label"]]
            node_enabled.append(record)
            if tag is not None:
                tag["status"] = "已启用"
                tag["pending"] = False
            enabled.append(record)
            key = self._key(node, item["label"])
            self.pending.pop(key, None)
        receipt = self._build_receipt(receipt_id, check, preview, "通过", now, enabled=enabled)
        self.receipts[receipt_id] = receipt
        preview["confirmed"] = True
        return {
            "ok": True,
            "message": f"{len(enabled)} 项标签已在节点 {node} 启用",
            "receipt": receipt,
            "enabled": enabled,
            "coverage": self.node_coverage(node),
        }

    # ————————————————————————————————————————————
    # 复核队列后续处理：未迁移项可立即生效或回到复核
    # ————————————————————————————————————————————
    def resolve_pending(self, key: str, action: str) -> dict[str, Any]:
        key = str(key or "").strip()
        item = self.pending.get(key)
        if item is None:
            return {"ok": False, "message": f"复核项 {key} 不存在或已处理"}
        node, label = item["node"], item["label"]
        action = str(action or "").strip()

        if action == "回到复核":
            item["status"] = self.PENDING_REVIEW
            item["detail"] = "人工判定回到复核，等待重新归属核对"
            item["updated_at"] = self._now()
            return {"ok": True, "message": f"标签「{label}」已回到复核队列", "pending": item}

        if action != "立即生效":
            return {"ok": False, "message": f"不支持的复核动作：{action}"}

        if item["status"] == self.PENDING_MIGRATED:
            return {"ok": False, "message": f"标签「{label}」已迁走，不能在节点 {node} 生效"}

        # 立即生效前再做一次服务端归属核对，独立 check_id、独立回执，
        # 不与任何历史回执混合。
        check = self._check_ownership(node, [label])
        if not check["all_matched"]:
            owner = check["items"][0]["owner_node"]
            item["status"] = self.PENDING_MIGRATED
            item["detail"] = f"生效核对失败：标签当前归属节点 {owner or '未知'}"
            item["updated_at"] = self._now()
            receipt_id = self._new_receipt_id()
            receipt = self._build_receipt(
                receipt_id, check, None, "冲突", self._now(),
                migrated=[{"label": label, "owner_node": owner, "pending_key": key}],
            )
            self.receipts[receipt_id] = receipt
            item["receipt_id"] = receipt_id
            return {
                "ok": False,
                "message": f"标签「{label}」已不属于节点 {node}，生效被拒绝并标记为已迁移",
                "receipt": receipt,
                "pending": item,
                "coverage": self.node_coverage(node),
            }

        now = self._now()
        receipt_id = self._new_receipt_id()
        tag = self.tags.find_owned(label, node)
        record = {
            "label": label,
            "version": str(tag.get("标签版本", "")) if tag else "",
            "enabled_at": now,
            "check_id": check["check_id"],
            "receipt_id": receipt_id,
        }
        node_enabled = self.enabled_by_node.setdefault(node, [])
        node_enabled[:] = [r for r in node_enabled if r["label"] != label]
        node_enabled.append(record)
        if tag is not None:
            tag["status"] = "已启用"
            tag["pending"] = False
        receipt = self._build_receipt(receipt_id, check, None, "通过", now, enabled=[record])
        self.receipts[receipt_id] = receipt
        item["status"] = self.PENDING_EFFECTIVE
        item["detail"] = "复核后立即生效，启用结果已写入节点"
        item["check_id"] = check["check_id"]
        item["receipt_id"] = receipt_id
        item["updated_at"] = now
        return {
            "ok": True,
            "message": f"标签「{label}」已在节点 {node} 立即生效",
            "receipt": receipt,
            "pending": item,
            "coverage": self.node_coverage(node),
        }

    # ————————————————————————————————————————————
    # 归属变更：标签迁走时同步作废该节点上的复核追踪
    # ————————————————————————————————————————————
    def transfer_tag(self, label: str, from_node: str, target_node: str) -> dict[str, Any]:
        tag, message = self.tags.transfer_tag(label, from_node, target_node)
        if tag is None:
            return {"ok": False, "message": message}
        # 源节点上若还有这标签的复核项，标记为已迁移，页面据此停止生效动作。
        key = self._key(from_node, label)
        item = self.pending.get(key)
        if item is not None and item["status"] != self.PENDING_MIGRATED:
            item["status"] = self.PENDING_MIGRATED
            item["detail"] = f"标签已迁移到节点 {target_node}，原复核项终止"
            item["updated_at"] = self._now()
        # 源节点启用结果中移除该标签（启用结果只反映当前归属本节点的标签）。
        if from_node in self.enabled_by_node:
            self.enabled_by_node[from_node] = [
                r for r in self.enabled_by_node[from_node] if r["label"] != label
            ]
        return {"ok": True, "message": message, "tag": tag}

    # ————————————————————————————————————————————
    # 节点覆盖单：这次在该节点实际能下发/已启用的标签
    # ————————————————————————————————————————————
    def node_coverage(self, node: str) -> dict[str, Any]:
        node = str(node or "").strip()
        owned = self.tags.list_owned(node)
        enabled = list(self.enabled_by_node.get(node, []))
        enabled_labels = {r["label"] for r in enabled}
        pending_items = [p for p in self.pending.values() if p["node"] == node]
        return {
            "node": node,
            "owned_tags": [
                {
                    "label": str(t.get("标签名称", "")),
                    "version": str(t.get("标签版本", "")),
                    "status": str(t.get("status", "")),
                }
                for t in owned
            ],
            "enabled": enabled,  # 已启用标签只能从这里核对
            "deployable_labels": [
                str(t.get("标签名称", "")) for t in owned
                if str(t.get("标签名称", "")) not in enabled_labels
            ],
            "pending": pending_items,
            "enabled_count": len(enabled),
            "owned_count": len(owned),
        }

    # ————————————————————————————————————————————
    # 单据查询
    # ————————————————————————————————————————————
    def list_previews(self) -> list[dict[str, Any]]:
        return list(self.previews.values())

    def list_receipts(self) -> list[dict[str, Any]]:
        return list(self.receipts.values())

    def list_pending(self, node: str | None = None) -> list[dict[str, Any]]:
        if node:
            node = node.strip()
            return [p for p in self.pending.values() if p["node"] == node]
        return list(self.pending.values())

    # ————————————————————————————————————————————
    # 内部工具
    # ————————————————————————————————————————————
    def _build_receipt(
        self,
        receipt_id: str,
        check: dict[str, Any],
        preview: dict[str, Any] | None,
        result: str,
        now: str,
        *,
        migrated: list[dict[str, Any]] | None = None,
        enabled: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        # 一份回执只绑定一次归属核对（check_id），杜绝混合两次核对结果。
        return {
            "receipt_id": receipt_id,
            "check_id": check["check_id"],
            "preview_id": preview["preview_id"] if preview else None,
            "node": check["node"],
            "labels": [i["label"] for i in check["items"]],
            "result": result,
            "items": check["items"],
            "migrated": migrated or [],
            "enabled": enabled or [],
            "created_at": now,
        }

    def _new_receipt_id(self) -> str:
        self._seq += 1
        return f"RCP-{datetime.now():%Y%m%d%H%M%S}-{self._seq:04d}"

    @staticmethod
    def _key(node: str, label: str) -> str:
        return f"{node}::{label}"

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
