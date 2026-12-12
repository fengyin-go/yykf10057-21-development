"""未验行办件回执领域服务。

区分空校验输入的两类成因：
- 无样本：批次下没有任何采样行，属于登记缺失，回执无法开立；
- 素材尚未到齐：采样行存在，但其中部分行缺少可实际调阅的原件，
  回执照常开立，并把这些行登记为“缺项（待原件）”，允许值班员补交原件。

回执按行跟踪每份采样的原件证据与确认状态，使“无法调阅的采样不能按
已经校验通过入账”，并支持同一批中一份已查样本先行阶段确认、另一份
待资料齐备后再补核签收；后到材料只补登记对应行，不能取代其它行已经
确认的证据。
"""
from __future__ import annotations

import time
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 行级（单份采样）状态
LINE_PENDING = "待原件"        # 采样已登记，原件尚未到齐，无依据可验
LINE_READY = "已收原件"       # 原件已实际收到，可据以核验
LINE_CONFIRMED = "已确认"      # 已实际核对原件，确认生效

# 回执（整批）状态
RECEIPT_OPEN = "待确认"
RECEIPT_PARTIAL = "部分确认"
RECEIPT_CONFIRMED = "已确认"


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class VerificationService(BaseModuleService):
    MODULE = "verification"
    ENTITY = "未验行办件回执"
    OPERATION_TERM = "阶段确认"
    LIST_FIELDS = [
        "批次编号", "登记编号", "负责人", "生效版本", "附注",
        "缺项行数", "待验行数", "已确认行数", "整批签收",
    ]
    REQUIRED_FIELDS = ["批次编号", "采样清单"]
    STATUS_ORDER = [RECEIPT_OPEN, RECEIPT_PARTIAL, RECEIPT_CONFIRMED, "已撤回"]
    # 通用资源动作里只保留整批层面的两个动作；行级补交/核对/阶段确认
    # 走专用端点，以保证“按实际收到的原件”逐行处理。
    ACTION_RULES = {"整批签收": RECEIPT_CONFIRMED, "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------ #
    # 开立回执
    # ------------------------------------------------------------------ #
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """开立未验行办件回执。

        采样清单为空属于“无样本”（无样本可办），直接退回；
        清单内个别行缺原件属于“素材尚未到齐”，正常开立并登记为待原件。
        """
        samples = values.get("采样清单")
        # 无样本：与“素材未到齐”区分开，不允许开立回执（置于必填校验之前，
        # 因为空清单本身就是“没有采样”，而不是字段漏填）。
        if not samples:
            return None, ["采样清单（无样本，无可核对采样，无法开立回执）"]

        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        if not isinstance(samples, list):
            return None, ["采样清单（格式应为采样行列表）"]

        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "批次编号": values.get("批次编号"),
            "登记编号": values.get("登记编号")
            or f"VRCP-{values.get('批次编号')}-{int(time.time())}",
            "负责人": values.get("负责人") or "值班员",
            "生效版本": values.get("生效版本") or "1.0",
            "附注": values.get("附注") or "",
            "采样行": [],
            "整批签收": False,
            "status": RECEIPT_OPEN,
            "pending": True,
            "abnormal": False,
        }
        for index, sample in enumerate(samples, start=1):
            sample_code = str(
                sample.get("采样编号") or sample.get("行号") or f"{entry['批次编号']}-{index}"
            )
            has_original = bool(sample.get("原件已到"))
            entry["采样行"].append({
                "行号": index,
                "采样编号": sample_code,
                "原件证据": sample.get("原件证据") or "",
                "行状态": LINE_READY if has_original else LINE_PENDING,
                "已确认": False,
                "确认时间": None,
                "补交记录": [],
                "核验记录": [],
            })
        self._refresh(entry)
        rows.append(entry)
        return entry, []

    # ------------------------------------------------------------------ #
    # 回执解释：让报告/值班员辨认已核对与尚无依据的行
    # ------------------------------------------------------------------ #
    def explain_receipt(self, receipt_id: int) -> dict[str, Any]:
        entry = store.find(self.MODULE, receipt_id)
        if entry is None:
            return {"receipt_id": receipt_id, "found": False}
        lines = entry.get("采样行", [])
        verified = [ln for ln in lines if ln.get("已确认")]
        missing = [ln for ln in lines if ln.get("行状态") == LINE_PENDING]
        # 已收原件（含已核对待确认）但尚未确认生效的行
        ready = [ln for ln in lines if not ln.get("已确认") and ln.get("行状态") != LINE_PENDING]
        if verified and not missing and not ready:
            effect = "整批已确认生效"
        elif verified:
            effect = "部分行确认已生效（仅已确认采样入账），其余行待原件或待确认，未入账"
        elif ready:
            effect = "尚无行确认；已有原件的行可核对，确认前不入账"
        else:
            effect = "尚无行确认；全部行缺原件，无依据可验，不能入账"
        return {
            "found": True,
            "receipt_id": entry["id"],
            "登记编号": entry.get("登记编号"),
            "批次编号": entry.get("批次编号"),
            "回执状态": entry.get("status"),
            "整批签收": bool(entry.get("整批签收")),
            "已核对行": [
                {"行号": ln["行号"], "采样编号": ln["采样编号"], "确认时间": ln.get("确认时间")}
                for ln in verified
            ],
            "缺项待原件行": [
                {"行号": ln["行号"], "采样编号": ln["采样编号"]} for ln in missing
            ],
            "已收原件待核行": [
                {"行号": ln["行号"], "采样编号": ln["采样编号"]} for ln in ready
            ],
            "确认效力": effect,
            "入账采样编号": [ln["采样编号"] for ln in verified],
            "未入账采样编号": [ln["采样编号"] for ln in lines if not ln.get("已确认")],
        }

    # ------------------------------------------------------------------ #
    # 值班员补交原件：未验行办件回执真正可补交
    # ------------------------------------------------------------------ #
    def supplement_evidence(
        self, receipt_id: int, line_no: int, evidence: str, operator: str = "值班员",
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, receipt_id)
            if entry is None:
                return None, f"回执 {receipt_id} 不存在或已归档"
            line = self._find_line(entry, line_no)
            if line is None:
                return None, f"回执 {receipt_id} 无第 {line_no} 行采样"
            if not str(evidence or "").strip():
                return None, "补交必须登记实际收到的原件证据，禁止空件补交"
            if line.get("原件证据"):
                # 后到材料不能取代原来已经确认/已登记的另一行证据
                return None, (
                    f"第 {line_no} 行（{line['采样编号']}）原件证据已登记，"
                    "后到材料不能取代既有证据"
                )
            line["原件证据"] = evidence.strip()
            line["行状态"] = LINE_READY
            line["补交记录"].append({"时间": _now(), "证据": evidence.strip(), "经办人": operator})
            self._refresh(entry)
            return entry, f"第 {line_no} 行（{line['采样编号']}）原件已补交，可据以核验"

    # ------------------------------------------------------------------ #
    # 核对校验缺项：实际核对已到原件
    # ------------------------------------------------------------------ #
    def verify_sample(
        self, receipt_id: int, line_no: int, operator: str = "值班员",
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, receipt_id)
            if entry is None:
                return None, f"回执 {receipt_id} 不存在或已归档"
            line = self._find_line(entry, line_no)
            if line is None:
                return None, f"回执 {receipt_id} 无第 {line_no} 行采样"
            if line.get("已确认"):
                return entry, f"第 {line_no} 行（{line['采样编号']}）已核对确认，无需重复核验"
            if line.get("行状态") == LINE_PENDING or not line.get("原件证据"):
                # 无法调阅的采样不能按已经校验通过处理
                return None, (
                    f"第 {line_no} 行（{line['采样编号']}）原件未到、无法调阅，"
                    "不能核验通过，请先补交原件"
                )
            # 核验只登记“已据原件核对”，是否确认生效交由阶段确认决定
            line["核验记录"].append(
                {"时间": _now(), "经办人": operator, "动作": "核对原件", "依据": line["原件证据"]}
            )
            self._refresh(entry)
            return entry, f"第 {line_no} 行（{line['采样编号']}）已据原件核对，待阶段确认生效"

    # ------------------------------------------------------------------ #
    # 阶段确认 / 提交复查端：支持单行，也支持整批待齐
    # ------------------------------------------------------------------ #
    def stage_confirm(
        self,
        receipt_id: int,
        line_no: int | None = None,
        operator: str = "主管",
        scope: str = "sample",
    ) -> tuple[dict[str, Any] | None, str]:
        """主管凭原回执发起阶段确认。

        scope=sample：只确认 line_no 指定的单个已查样本（部分签收）；
        scope=batch：要求整批资料齐备，缺一不可，否则明确返回“待齐”。
        """
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, receipt_id)
            if entry is None:
                return None, f"回执 {receipt_id} 不存在或已归档"
            lines = entry.get("采样行", [])

            if scope == "batch":
                missing = [ln for ln in lines if ln.get("行状态") == LINE_PENDING]
                if missing:
                    self._refresh(entry)
                    return entry, (
                        "整批资料尚未到齐，明确待齐：缺原件行 "
                        + "、".join(f"{ln['行号']}({ln['采样编号']})" for ln in missing)
                    )
                # 原件均已到齐：把已核对但尚未逐行确认的行一并确认后整批签收
                for ln in lines:
                    if not ln.get("已确认"):
                        ln["核验记录"].append(
                            {"时间": _now(), "经办人": operator,
                             "动作": "整批核对确认", "依据": ln.get("原件证据")}
                        )
                    ln["已确认"] = True
                    ln["行状态"] = LINE_CONFIRMED
                    ln["确认时间"] = ln.get("确认时间") or _now()
                entry["整批签收"] = True
                self._refresh(entry)
                return entry, "整批资料齐备并全部核对，正式签收整批"

            # 单行阶段确认：允许已查样本单独确认
            if line_no is None:
                return None, "单行阶段确认必须指定采样行号"
            line = self._find_line(entry, line_no)
            if line is None:
                return None, f"回执 {receipt_id} 无第 {line_no} 行采样"
            if line.get("已确认"):
                self._refresh(entry)
                return entry, f"第 {line_no} 行（{line['采样编号']}）阶段确认已经生效"
            if line.get("行状态") == LINE_PENDING or not line.get("原件证据"):
                return None, (
                    f"第 {line_no} 行（{line['采样编号']}）无原件依据，阶段确认待齐，"
                    "不能按已校验通过入账"
                )
            line["行状态"] = LINE_CONFIRMED
            line["已确认"] = True
            line["确认时间"] = _now()
            line["核验记录"].append(
                {"时间": _now(), "经办人": operator, "动作": "阶段确认", "依据": line["原件证据"]}
            )
            self._refresh(entry)
            return entry, f"第 {line_no} 行（{line['采样编号']}）阶段确认已生效（其余行不受影响）"

    # ------------------------------------------------------------------ #
    # 复查端：凭回执实际尝试提交阶段签收，返回已采纳或明确待齐
    # ------------------------------------------------------------------ #
    def submit_to_review(
        self, receipt_id: int, line_no: int | None = None, scope: str = "sample",
    ) -> dict[str, Any]:
        entry = store.find(self.MODULE, receipt_id)
        if entry is None:
            return {"ok": False, "found": False, "message": f"回执 {receipt_id} 不存在"}
        lines = entry.get("采样行", [])

        if scope == "batch":
            missing = [ln for ln in lines if ln.get("行状态") == LINE_PENDING]
            if missing or not entry.get("整批签收"):
                return {
                    "ok": False,
                    "result": "待齐",
                    "message": "复查端未采纳整批签收：资料尚未齐备",
                    "缺项行": [
                        {"行号": ln["行号"], "采样编号": ln["采样编号"]}
                        for ln in (missing or [ln for ln in lines if not ln.get("已确认")])
                    ],
                    "receipt": entry,
                }
            return {
                "ok": True,
                "result": "已采纳",
                "message": "复查端已采纳整批阶段签收",
                "采纳采样编号": [ln["采样编号"] for ln in lines],
                "receipt": entry,
            }

        if line_no is None:
            return {"ok": False, "result": "拒绝", "message": "单行提交必须指定采样行号"}
        line = self._find_line(entry, line_no)
        if line is None:
            return {"ok": False, "result": "拒绝", "message": f"无第 {line_no} 行采样"}
        if line.get("已确认"):
            return {
                "ok": True,
                "result": "已采纳",
                "message": f"第 {line_no} 行（{line['采样编号']}）阶段签收已被复查端采纳",
                "采纳采样编号": [line["采样编号"]],
                "依据证据": line.get("原件证据"),
                "receipt": entry,
            }
        return {
            "ok": False,
            "result": "待齐",
            "message": (
                f"第 {line_no} 行（{line['采样编号']}）原件未到、无核对依据，"
                "复查端明确待齐，不予入账"
            ),
            "缺项行": [{"行号": line["行号"], "采样编号": line["采样编号"]}],
            "receipt": entry,
        }

    # ------------------------------------------------------------------ #
    # 报告关联：报告按回执辨认已核对 / 尚无依据的行
    # ------------------------------------------------------------------ #
    def receipt_report_view(self, receipt_id: int) -> dict[str, Any]:
        """供报告接口使用：按实际收到的证据关联各行，未验行不计入通过。"""
        explanation = self.explain_receipt(receipt_id)
        if not explanation.get("found"):
            return explanation
        entry = store.find(self.MODULE, receipt_id)
        lines = entry.get("采样行", [])
        verified = [ln for ln in lines if ln.get("已确认")]
        missing = [ln for ln in lines if ln.get("行状态") == LINE_PENDING]
        ready = [ln for ln in lines if not ln.get("已确认") and ln.get("行状态") != LINE_PENDING]
        return {
            **explanation,
            "关联报告编号": f"RPT-VRCP-{receipt_id}",
            "采样总数": len(lines),
            "已核对行数": len(verified),
            "缺项行数": len(missing),
            "待核验行数": len(ready),
            # 只有实际核对通过、确有原件依据的行才计入通过/入账
            "可入账通过行数": len(verified),
            "证据关联": [
                {
                    "行号": ln["行号"],
                    "采样编号": ln["采样编号"],
                    "行状态": ln.get("行状态"),
                    "已确认": bool(ln.get("已确认")),
                    "原件证据": ln.get("原件证据") or "",
                    "计入通过": bool(ln.get("已确认")),
                }
                for ln in lines
            ],
        }

    # ------------------------------------------------------------------ #
    # 通用资源动作：整批层面的签收/撤回，需联动行级证据状态
    # ------------------------------------------------------------------ #
    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action not in self.ACTION_RULES:
            return super()._run_action(entry_id, action)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "整批签收":
            lines = entry.get("采样行", [])
            missing = [ln for ln in lines if ln.get("行状态") == LINE_PENDING]
            if missing:
                return None, (
                    "整批资料尚未到齐，不能整批签收，缺原件行："
                    + "、".join(f"{ln['行号']}({ln['采样编号']})" for ln in missing)
                )
            for ln in lines:
                if not ln.get("已确认"):
                    ln["核验记录"].append(
                        {"时间": _now(), "经办人": entry.get("负责人", "值班员"),
                         "动作": "整批核对确认", "依据": ln.get("原件证据")}
                    )
                ln["已确认"] = True
                ln["行状态"] = LINE_CONFIRMED
                ln["确认时间"] = ln.get("确认时间") or _now()
            entry["整批签收"] = True
            self._refresh(entry)
            return entry, "未验行办件回执已整批签收"

        if action == "撤回记录":
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "未验行办件回执已撤回"

        return super()._run_action(entry_id, action)

    # ------------------------------------------------------------------ #
    # 内部工具
    # ------------------------------------------------------------------ #
    @staticmethod
    def _find_line(entry: dict[str, Any], line_no: int) -> dict[str, Any] | None:
        return next((ln for ln in entry.get("采样行", []) if ln.get("行号") == line_no), None)

    @staticmethod
    def _refresh(entry: dict[str, Any]) -> None:
        lines = entry.get("采样行", [])
        confirmed = sum(1 for ln in lines if ln.get("已确认"))
        missing = sum(1 for ln in lines if ln.get("行状态") == LINE_PENDING)
        ready = sum(
            1 for ln in lines
            if not ln.get("已确认") and ln.get("行状态") != LINE_PENDING
        )
        entry["缺项行数"] = str(missing)
        entry["待验行数"] = str(ready)
        entry["已确认行数"] = str(confirmed)
        entry["整批签收"] = bool(entry.get("整批签收")) or (
            confirmed == len(lines) and len(lines) > 0 and missing == 0
        )
        if missing == 0 and ready == 0 and confirmed == len(lines) and lines:
            entry["status"] = RECEIPT_CONFIRMED
        elif confirmed > 0:
            entry["status"] = RECEIPT_PARTIAL
        else:
            entry["status"] = RECEIPT_OPEN
        entry["pending"] = entry["status"] != RECEIPT_CONFIRMED
        entry["abnormal"] = missing > 0
