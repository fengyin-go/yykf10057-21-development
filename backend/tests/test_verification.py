"""核对校验缺项 / 未验行办件回执的契约与业务场景测试。

场景（K50 同批两份采样）：
- A 原件已到并实际审核；B 无原件、无法调阅；
- 无样本与素材未到齐必须区分；
- 主管可凭原回执单独确认 A，也可选择整批待齐后再签收；
- 回执能辨认已核对/尚无依据的行并解释确认效力；
- 复查端对 A 的阶段签收返回已采纳或明确待齐；
- B 的后到原件只补本行，不能取代 A 已确认的证据；
- 报告按回执关联实际证据，未验行不计入通过/入账。
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.routers import verification as verification_router
from app.routers import pipeline as pipeline_router
from app.routers.verification import (
    ReceiptCreate,
    ReviewSubmitPayload,
    SampleInput,
    StageConfirmPayload,
    SupplementPayload,
)
from app.services import service_for
from app.services.verification import (
    LINE_CONFIRMED,
    LINE_PENDING,
    LINE_READY,
    RECEIPT_PARTIAL,
)


class VerificationScenarioTests(unittest.TestCase):
    def setUp(self):
        import sys
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(os.environ, {"WORKBENCH_DB": str(Path(temp) / "wb.sqlite3")})
        )
        # 用临时库重新构造一个 Store，并替换所有服务模块里 from app.store import store
        # 绑定到的模块级单例，保证测试互不污染。
        from app import store as store_module
        new_store = store_module.Store()
        self.enterContext(patch.object(store_module, "store", new_store))
        for name, module in list(sys.modules.items()):
            if name.startswith("app.services.") and isinstance(
                getattr(module, "store", None), store_module.Store
            ):
                self.enterContext(patch.object(module, "store", new_store))
        self.svc = service_for("verification")

    def _open_k50(self) -> int:
        payload = ReceiptCreate(
            批次编号="K50",
            采样清单=[
                SampleInput(采样编号="K50-A", 原件已到=True, 原件证据="A原件.pdf"),
                SampleInput(采样编号="K50-B", 原件已到=False),
            ],
        )
        result = verification_router.open_receipt(payload)
        self.assertTrue(result.ok, result.message)
        return result.entry["id"]

    def test_no_sample_distinguished_from_missing_material(self):
        # 无样本：拒绝开立回执，明确提示无样本
        # 路由契约层：空清单直接被 pydantic 拒绝（min_length=1）
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            ReceiptCreate(批次编号="EMPTY", 采样清单=[])
        # 服务层：模拟绕过 pydantic 的空清单，区分“无样本”
        entry, missing = self.svc.create_entry({"批次编号": "EMPTY", "采样清单": []})
        self.assertIsNone(entry)
        self.assertTrue(any("无样本" in m for m in missing))

        # 素材未到齐（有采样、B 缺原件）：回执正常开立，B 登记为待原件
        receipt_id = self._open_k50()
        receipt = self.svc.get_entry(receipt_id)
        lines = receipt["采样行"]
        self.assertEqual(lines[0]["行状态"], LINE_READY)
        self.assertEqual(lines[1]["行状态"], LINE_PENDING)
        self.assertEqual(receipt["缺项行数"], "1")
        self.assertTrue(receipt["abnormal"])

    def test_unviewable_sample_cannot_pass_verification(self):
        receipt_id = self._open_k50()
        # B 无原件，核验必须被拒绝
        entry, message = self.svc.verify_sample(receipt_id, 2)
        self.assertIsNone(entry)
        self.assertIn("不能核验通过", message)
        # A 有原件可核验；核验只登记核对结果，确认生效交由阶段确认
        entry, message = self.svc.verify_sample(receipt_id, 1)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["采样行"][0]["行状态"], LINE_READY)
        self.assertFalse(entry["采样行"][0]["已确认"])

    def test_single_sample_stage_confirm_and_explanation(self):
        receipt_id = self._open_k50()
        self.svc.verify_sample(receipt_id, 1)

        # 主管凭原回执单独确认 A（部分签收）
        result = verification_router.stage_confirm(
            receipt_id, StageConfirmPayload(行号=1, 范围="sample", 经办人="主管")
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.entry["status"], RECEIPT_PARTIAL)
        self.assertFalse(result.entry["整批签收"])

        # 回执解释：A 已核对、B 缺项，确认效力说明清楚
        explanation = verification_router.explain_receipt(receipt_id).entry
        self.assertEqual([x["采样编号"] for x in explanation["已核对行"]], ["K50-A"])
        self.assertEqual([x["采样编号"] for x in explanation["缺项待原件行"]], ["K50-B"])
        self.assertIn("部分行确认已生效", explanation["确认效力"])
        self.assertEqual(explanation["入账采样编号"], ["K50-A"])
        self.assertEqual(explanation["未入账采样编号"], ["K50-B"])

    def test_batch_confirm_waits_for_complete_material(self):
        receipt_id = self._open_k50()
        self.svc.verify_sample(receipt_id, 1)

        # 整批签收：B 缺原件，必须明确待齐，不能整批签收
        result = verification_router.stage_confirm(
            receipt_id, StageConfirmPayload(范围="batch", 经办人="主管")
        )
        self.assertTrue(result.ok, result.message)  # 回执仍在，返回待齐说明
        self.assertIn("待齐", result.message)
        self.assertFalse(result.entry["整批签收"])

    def test_review_submit_adopted_or_waiting(self):
        receipt_id = self._open_k50()
        self.svc.verify_sample(receipt_id, 1)
        self.svc.stage_confirm(receipt_id, line_no=1, scope="sample")

        # A 提交复查端：已采纳
        adopted = verification_router.review_submit(
            receipt_id, ReviewSubmitPayload(行号=1, 范围="sample")
        ).entry
        self.assertEqual(adopted["result"], "已采纳")
        self.assertEqual(adopted["采纳采样编号"], ["K50-A"])

        # B 提交复查端：明确待齐
        waiting = verification_router.review_submit(
            receipt_id, ReviewSubmitPayload(行号=2, 范围="sample")
        ).entry
        self.assertEqual(waiting["result"], "待齐")
        self.assertFalse(waiting["ok"])

    def test_late_evidence_supplements_but_never_replaces_confirmed_line(self):
        receipt_id = self._open_k50()
        self.svc.verify_sample(receipt_id, 1)
        self.svc.stage_confirm(receipt_id, line_no=1, scope="sample")
        a_evidence_before = self.svc.get_entry(receipt_id)["采样行"][0]["原件证据"]

        # B 原件迟到，值班员凭原回执补交
        result = verification_router.supplement(
            receipt_id, 2, SupplementPayload(原件证据="B后到原件.pdf", 经办人="值班员")
        )
        self.assertTrue(result.ok, result.message)
        lines = result.entry["采样行"]
        self.assertEqual(lines[1]["行状态"], LINE_READY)
        self.assertEqual(lines[1]["原件证据"], "B后到原件.pdf")
        # A 的证据与确认状态不受影响
        self.assertEqual(lines[0]["原件证据"], a_evidence_before)
        self.assertTrue(lines[0]["已确认"])

        # 已登记证据的行不能再被后到材料取代
        again, message = self.svc.supplement_evidence(receipt_id, 1, "另一份材料.pdf")
        self.assertIsNone(again)
        self.assertIn("不能取代", message)

        # 补核 B，随后整批可签收
        self.svc.verify_sample(receipt_id, 2)
        result = verification_router.stage_confirm(
            receipt_id, StageConfirmPayload(范围="batch", 经办人="主管")
        )
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.entry["整批签收"])
        # 复查端整批采纳
        review = verification_router.review_submit(
            receipt_id, ReviewSubmitPayload(范围="batch")
        ).entry
        self.assertEqual(review["result"], "已采纳")

    def test_report_links_actual_evidence_and_excludes_unverified_rows(self):
        receipt_id = self._open_k50()
        self.svc.verify_sample(receipt_id, 1)
        self.svc.stage_confirm(receipt_id, line_no=1, scope="sample")

        # 报告视图：只有 A 计入通过，B 缺项不入账
        view = verification_router.report_view(receipt_id).entry
        self.assertEqual(view["可入账通过行数"], 1)
        self.assertEqual(view["缺项行数"], 1)
        associations = {a["采样编号"]: a for a in view["证据关联"]}
        self.assertTrue(associations["K50-A"]["计入通过"])
        self.assertFalse(associations["K50-B"]["计入通过"])

        # 经管道接口落库一份校验报告
        report_result = pipeline_router.receipt_report(receipt_id=receipt_id)
        self.assertTrue(report_result.ok, report_result.message)
        report = report_result.entry["report"]
        self.assertEqual(report["校验行数"], "2")
        self.assertEqual(report["已入账行数"], "1")
        self.assertEqual(report["通过行数"], "1")
        self.assertEqual(report["缺项行数"], "1")
        self.assertEqual(report["关联回执"], str(receipt_id))
        self.assertEqual(report["status"], "待确认")  # B 未齐，报告不能定稿

        # 质量统计按已入账口径，缺项行不会被当作通过
        stats = service_for("quality").aggregate_pipeline_stats()
        self.assertEqual(stats["total_checked_rows"], 2)
        self.assertEqual(stats["total_passed_rows"], 1)
        self.assertEqual(stats["total_missing_rows"], 1)


if __name__ == "__main__":
    unittest.main()
