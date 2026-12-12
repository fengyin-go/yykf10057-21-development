"""核对校验缺项端点：未验行办件回执的开立、补交原件、逐行核验、
阶段确认、复查端提交与报告关联。

与通用资源接口的区别在于：这里按“实际收到的原件证据”逐行处理，
无法调阅原件的采样一律不能按已校验通过入账。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.schemas import ActionResult
from app.services import service_for

router = APIRouter(prefix="/api/verification", tags=["核对校验缺项"])


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SampleInput(_Strict):
    采样编号: str = Field(min_length=1)
    原件已到: bool = False
    原件证据: str | None = None


class ReceiptCreate(_Strict):
    批次编号: str = Field(min_length=1)
    采样清单: list[SampleInput] = Field(min_length=1)
    登记编号: str | None = None
    负责人: str | None = None
    生效版本: str | None = None
    附注: str | None = None


class LineAction(_Strict):
    经办人: str | None = "值班员"


class SupplementPayload(_Strict):
    原件证据: str = Field(min_length=1)
    经办人: str | None = "值班员"


class StageConfirmPayload(_Strict):
    行号: int | None = Field(default=None, ge=1)
    范围: str = Field(default="sample", pattern="^(sample|batch)$")
    经办人: str | None = "主管"


class ReviewSubmitPayload(_Strict):
    行号: int | None = Field(default=None, ge=1)
    范围: str = Field(default="sample", pattern="^(sample|batch)$")


def _svc():
    return service_for("verification")


@router.post("/receipts", response_model=ActionResult)
def open_receipt(payload: ReceiptCreate) -> ActionResult:
    """开立未验行办件回执。

    采样清单为空（无样本）拒绝开立；个别行缺原件（素材未到齐）正常开立，
    对应行登记为“待原件”。
    """
    values = payload.model_dump(by_alias=True)
    entry, missing = _svc().create_entry(values)
    if missing:
        return ActionResult(ok=False, message=f"无法开立回执：{'、'.join(missing)}")
    return ActionResult(ok=True, message="未验行办件回执已开立", entry=entry)


@router.get("/receipts/{receipt_id}", response_model=ActionResult)
def get_receipt(receipt_id: int) -> ActionResult:
    entry = _svc().get_entry(receipt_id)
    if entry is None:
        return ActionResult(ok=False, message=f"回执 {receipt_id} 不存在或已归档")
    return ActionResult(ok=True, message="查询成功", entry=entry)


@router.get("/receipts/{receipt_id}/explanation", response_model=ActionResult)
def explain_receipt(receipt_id: int) -> ActionResult:
    """回执解释：辨认已经核对和尚无依据的行，说明各行确认是否生效。"""
    view = _svc().explain_receipt(receipt_id)
    if not view.get("found"):
        return ActionResult(ok=False, message=view.get("message", f"回执 {receipt_id} 不存在"))
    return ActionResult(ok=True, message="回执核对说明", entry=view)


@router.post("/receipts/{receipt_id}/lines/{line_no}/supplement", response_model=ActionResult)
def supplement(receipt_id: int, line_no: int, payload: SupplementPayload) -> ActionResult:
    """值班员凭回执补交后到原件；只登记本行，不触碰其它行证据。"""
    entry, message = _svc().supplement_evidence(
        receipt_id, line_no, payload.原件证据, payload.经办人 or "值班员"
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/receipts/{receipt_id}/lines/{line_no}/verify", response_model=ActionResult)
def verify_line(receipt_id: int, line_no: int, payload: LineAction) -> ActionResult:
    """核对校验缺项：实际调阅原件后核验该行；无原件不得核验通过。"""
    entry, message = _svc().verify_sample(
        receipt_id, line_no, payload.经办人 or "值班员"
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/receipts/{receipt_id}/stage-confirm", response_model=ActionResult)
def stage_confirm(receipt_id: int, payload: StageConfirmPayload) -> ActionResult:
    """主管凭原回执发起阶段确认（单行已查样本）或整批待齐签收。"""
    entry, message = _svc().stage_confirm(
        receipt_id,
        line_no=payload.行号,
        operator=payload.经办人 or "主管",
        scope=payload.范围,
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/receipts/{receipt_id}/review-submit", response_model=ActionResult)
def review_submit(receipt_id: int, payload: ReviewSubmitPayload) -> ActionResult:
    """凭回执向复查端实际尝试提交阶段签收：返回已采纳或明确待齐。"""
    result: dict[str, Any] = _svc().submit_to_review(
        receipt_id, line_no=payload.行号, scope=payload.范围
    )
    return ActionResult(
        ok=bool(result.get("ok")),
        message=result.get("message", ""),
        entry=result,
    )


@router.get("/receipts/{receipt_id}/report-view", response_model=ActionResult)
def report_view(receipt_id: int) -> ActionResult:
    """报告接口按回执关联实际收到的证据；未验行不计入通过/入账。"""
    view = _svc().receipt_report_view(receipt_id)
    if not view.get("found"):
        return ActionResult(ok=False, message=f"回执 {receipt_id} 不存在")
    return ActionResult(ok=True, message="回执关联报告视图", entry=view)
