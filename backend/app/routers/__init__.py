"""业务路由汇总：专用路由（跨模块、策略下发）必须先于通用资源路由注册。"""
from __future__ import annotations

from app.routers import cross_links, deploy, resource

ROUTERS = [cross_links, deploy, resource]
