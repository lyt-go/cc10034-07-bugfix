"""策略下发专用路由。

节点筛选、归属核对、预览/确认、复核处理和归属变更都收口在这里，
必须先于通用 /api/{module} 资源路由注册。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.schemas import (
    DeployConfirmPayload,
    DeployPreviewPayload,
    PendingResolvePayload,
    TagTransferPayload,
)
from app.services import service_for
from app.services.deploy_policy import DeployPolicyService
from app.services.deploy_tag import DeployTagService

router = APIRouter(prefix="/api/deploy", tags=["策略下发"])


def _deploy_service() -> DeployPolicyService:
    service = service_for("deploy_policy")
    assert isinstance(service, DeployPolicyService)
    return service


def _tag_service() -> DeployTagService:
    service = service_for("deploy_tag")
    assert isinstance(service, DeployTagService)
    return service


@router.get("/tags")
def list_tags(node: str | None = None) -> dict[str, Any]:
    """下发标签资源：可按归属节点精确过滤。"""
    tags = _tag_service()
    if node and node.strip():
        rows = tags.list_owned(node.strip())
    else:
        rows, _ = tags.list_entries(page=1, size=1_000_000)
    return {"items": rows, "total": len(rows)}


@router.get("/coverage")
def node_coverage(node: str) -> dict[str, Any]:
    """节点覆盖单：该节点名下标签、已启用结果、可下发标签与复核队列。"""
    return _deploy_service().node_coverage(node)


@router.post("/preview")
def preview_deploy(payload: DeployPreviewPayload) -> dict[str, Any]:
    """预览下发：服务端核对节点与标签归属，返回实际能下发的覆盖单。"""
    return _deploy_service().preview_deploy(payload.node, payload.labels)


@router.post("/confirm")
def confirm_deploy(payload: DeployConfirmPayload) -> dict[str, Any]:
    """确认下发：重新核对归属后决定立即生效还是回到复核。"""
    return _deploy_service().confirm_deploy(payload.preview_id)


@router.get("/previews")
def list_previews() -> dict[str, Any]:
    items = _deploy_service().list_previews()
    return {"items": items, "total": len(items)}


@router.get("/receipts")
def list_receipts() -> dict[str, Any]:
    items = _deploy_service().list_receipts()
    return {"items": items, "total": len(items)}


@router.get("/pending")
def list_pending(node: str | None = None) -> dict[str, Any]:
    items = _deploy_service().list_pending(node)
    return {"items": items, "total": len(items)}


@router.post("/pending/resolve")
def resolve_pending(payload: PendingResolvePayload) -> dict[str, Any]:
    """复核项后续动作：立即生效（再次服务端核对）或回到复核。"""
    return _deploy_service().resolve_pending(payload.key, payload.action)


@router.post("/transfer")
def transfer_tag(payload: TagTransferPayload) -> dict[str, Any]:
    """标签归属变更：迁走标签并同步终止源节点上的复核/启用追踪。"""
    return _deploy_service().transfer_tag(payload.label, payload.from_node, payload.target_node)
