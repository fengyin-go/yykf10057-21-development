"""质量统计领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用；
管道路由：quality(质量统计) 汇总通过率/异常率。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class QualityService(BaseModuleService):
    MODULE = "quality"
    ENTITY = "质量统计"
    OPERATION_TERM = "确认统计"
    ACTION_HOLD = None
    LIST_FIELDS = ["统计周期", "总校验量", "通过率", "异常率", "登记编号", "负责人", "生效版本", "附注"]
    REQUIRED_FIELDS = ["统计周期", "总校验量", "通过率"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认统计": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def aggregate_pipeline_stats(self) -> dict[str, Any]:
        """汇总全部管道执行的质量统计：通过率、异常率、隔离率。

        已入账行数优先于通过行数：无法调阅原件、尚未核对的采样不计入入账，
        避免把缺项行当作已校验通过。
        """
        all_reports = store.rows("report")

        def _int(row: dict, field: str) -> int:
            raw = str(row.get(field, "0"))
            return int(raw) if raw.isdigit() else 0

        total_checked = sum(_int(r, "校验行数") for r in all_reports)
        # 有“已入账行数”口径的报告按入账统计，旧报告回退到通过行数
        total_passed = sum(
            _int(r, "已入账行数") if str(r.get("已入账行数", "")).isdigit()
            else _int(r, "通过行数")
            for r in all_reports
        )
        total_failed = sum(_int(r, "异常行数") for r in all_reports)
        total_missing = sum(_int(r, "缺项行数") for r in all_reports)
        pass_rate = round(total_passed / total_checked * 100, 2) if total_checked > 0 else 0
        anomaly_rate = round(total_failed / total_checked * 100, 2) if total_checked > 0 else 0

        all_tasks = store.rows("task")
        anomaly_records = store.rows("anomaly")
        quarantine_records = [
            r for r in store.rows("quarantine") if r.get("status") == "已确认"
        ]

        return {
            "total_tasks": len(all_tasks),
            "total_reports": len(all_reports),
            "total_checked_rows": total_checked,
            "total_passed_rows": total_passed,
            "total_failed_rows": total_failed,
            "total_missing_rows": total_missing,
            "pass_rate_percent": pass_rate,
            "anomaly_rate_percent": anomaly_rate,
            "total_anomalies": len(anomaly_records),
            "quarantined_tasks": len(quarantine_records),
        }

    def compute_report_quality(self, report_id: int) -> dict[str, Any]:
        """计算单个报告的通过率和异常率。"""
        report = store.find("report", report_id)
        if report is None:
            return {"report_id": report_id, "found": False}
        total = int(report.get("校验行数", "0"))
        passed = int(report.get("通过行数", "0"))
        failed = int(report.get("异常行数", "0"))
        booked_raw = str(report.get("已入账行数", ""))
        booked = int(booked_raw) if booked_raw.isdigit() else passed
        missing_raw = str(report.get("缺项行数", "0"))
        missing = int(missing_raw) if missing_raw.isdigit() else 0
        pass_rate = round(booked / total * 100, 2) if total > 0 else 0
        anomaly_rate = round(failed / total * 100, 2) if total > 0 else 0
        anomalies = [
            a for a in store.rows("anomaly")
            if str(a.get("报告编号")) == str(report_id)
        ]
        return {
            "report": report,
            "total": total,
            "passed": passed,
            "failed": failed,
            "booked": booked,
            "missing": missing,
            "pass_rate": pass_rate,
            "anomaly_rate": anomaly_rate,
            "anomaly_count": len(anomalies),
            "found": True,
        }
