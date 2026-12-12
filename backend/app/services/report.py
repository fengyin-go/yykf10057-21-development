"""校验报告领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用；
管道路由：report(生成校验报告) → 汇总规则执行结果。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ReportService(BaseModuleService):
    MODULE = "report"
    ENTITY = "校验报告"
    OPERATION_TERM = "签收报告"
    ACTION_HOLD = None
    LIST_FIELDS = ["任务编号", "校验行数", "通过行数", "异常行数", "已入账行数", "缺项行数",
                   "关联回执", "登记编号", "负责人", "生效版本", "附注"]
    REQUIRED_FIELDS = ["任务编号", "校验行数", "通过行数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签收报告": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def generate_pipeline_report(
        self, task_ref: str, rule_results: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """根据管道规则执行结果生成校验报告。"""
        total = len(rule_results)
        passed = sum(1 for r in rule_results if r.get("passed"))
        failed = total - passed
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            report = {
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "任务编号": task_ref,
                "校验行数": str(total),
                "通过行数": str(passed),
                "异常行数": str(failed),
                # 已入账行数：实际核对通过、确有依据的行；管道报告默认等于通过行数
                "已入账行数": str(passed),
                "缺项行数": "0",
                "关联回执": "",
                "登记编号": f"RPT-{task_ref}",
                "负责人": "pipeline",
                "生效版本": "1.0",
                "附注": f"管道生成: 通过{passed}/{total}",
                "status": "已确认",
                "pending": False,
                "abnormal": failed > 0,
            }
            rows.append(report)
            return {"ok": True, "report": report, "passed": passed, "failed": failed}

    def generate_receipt_report(self, receipt_id: int) -> dict[str, Any]:
        """按未验行办件回执生成校验报告。

        报告通过回执关联实际收到的证据：只有已核对确认、确有原件依据的行
        才计入通过/已入账；缺原件、无法调阅的采样计入“缺项行数”，既不算
        通过也不按异常入账。
        """
        from app.services.verification import VerificationService

        view = VerificationService().receipt_report_view(receipt_id)
        if not view.get("found"):
            return {"ok": False, "message": f"回执 {receipt_id} 不存在"}

        total = int(view.get("采样总数", 0))
        credited = int(view.get("可入账通过行数", 0))
        missing = int(view.get("缺项行数", 0))
        pending_verify = int(view.get("待核验行数", 0))
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            report = {
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "任务编号": f"VRCP-{receipt_id}",
                "校验行数": str(total),
                "通过行数": str(credited),
                # 缺项行不属于规则校验失败，不计入异常行数
                "异常行数": "0",
                "已入账行数": str(credited),
                "缺项行数": str(missing),
                "关联回执": str(receipt_id),
                "登记编号": view.get("关联报告编号"),
                "负责人": "verification",
                "生效版本": "1.0",
                "附注": (
                    f"回执{receipt_id}关联: 已核对{credited}/{total}，"
                    f"缺原件{missing}行，待核验{pending_verify}行；未验行未入账"
                ),
                # 仍有缺项/待核行时报告不能定稿为已确认
                "status": "已确认" if missing == 0 and pending_verify == 0 else "待确认",
                "pending": not (missing == 0 and pending_verify == 0),
                "abnormal": missing > 0,
            }
            rows.append(report)
            return {
                "ok": True,
                "report": report,
                "passed": credited,
                "failed": 0,
                "missing": missing,
                "receipt_view": view,
            }
