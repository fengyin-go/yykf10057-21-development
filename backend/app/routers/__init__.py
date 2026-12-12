"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, pipeline, verification

# verification 含固定前缀 /api/verification，需在通用资源路由之前注册，
# 避免 /api/{module} 动态路径抢占。
ROUTERS = [verification, resource, pipeline]
