"""Exercise failure boundaries without a model server or a persistent database."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.agent.contracts import AgentResult, AgentStatus
from app.agent.operation.schemas.bills import BillItem
from app.agent.travel.services.document_ids import document_id
from app.schemas.agent import ChatRequest
from app.services.billing_guide import verified_guide
from app.services.billing_validation import validate_bills
from app.services.chat_submissions import share_submission
from app.services.receipts import restore_result
from app.services.smart_billing import SmartBillingService


@pytest.mark.parametrize(
    "fields",
    [
        {"query": " \t\n "},
        {"query": "改去苏州", "revision": True},
        {"query": "改去苏州", "revision": "1"},
    ],
)
def test_invalid_chat_input_is_rejected_before_work(fields):
    with pytest.raises(ValidationError):
        ChatRequest(**fields)


@pytest.mark.parametrize(
    "outcome",
    [
        {},
        [],
        {"status": "unknown", "message": "ok"},
        {"status": "success", "message": "ok", "citations": [1]},
    ],
)
def test_corrupt_receipt_is_never_replayed_as_success(outcome):
    result = SmartBillingService._result(
        SimpleNamespace(outcome=outcome, reply="已提交")
    )
    assert not result.ok and not result.retryable
    assert result.code == "receipt_unreadable"


def test_private_receipt_fields_are_not_replayed():
    result = AgentResult(AgentStatus.SUCCESS, "完成", data={"billing_ref": "bill"})
    stored = {**result.as_dict(), "_memory": {"cities": ["杭州"]}, "internal": 42}
    assert restore_result(stored) == result
    assert stored["_memory"] == {"cities": ["杭州"]}
    assert (
        SmartBillingService._result(
            SimpleNamespace(outcome=None, reply="旧回执")
        ).message
        == "旧回执"
    )


def test_category_adjustment_never_changes_the_tool_input_on_failure():
    original = BillItem(amount=96, category=5)
    candidates = {"北京": [original, BillItem(amount=75, category=5)]}
    with pytest.raises(HTTPException, match="无法确认"):
        validate_bills("替我登记，宁波买礼物96元，绍兴景区门票75元。", candidates)
    assert original.category == 5


def test_multiple_tool_batches_share_one_limit():
    with pytest.raises(HTTPException, match="50笔"):
        validate_bills(
            "杭州消费",
            {
                "杭州": [BillItem(amount=1, category=2)] * 25,
                "北京": [BillItem(amount=2, category=1)] * 26,
            },
        )


async def test_bad_citation_does_not_hide_valid_evidence():
    doc = document_id("guide.txt", "杭州")
    good = {
        "doc_id": doc,
        "chunk_id": doc + "-1",
        "title": "杭州景点",
        "source": "guide.txt",
        "quote": "西湖",
    }

    async def retrieve(_query):
        return AgentResult(
            AgentStatus.SUCCESS, "西湖", citations=[{**good, "chunk_id": None}, good]
        )

    result = await verified_guide("杭州", "景点", retrieve=retrieve)
    assert result.ok and result.citations == [good]


async def test_shared_request_is_isolated_by_user_and_released_after_interruption():
    request = ChatRequest(query="杭州午餐20元", request_id=uuid4())
    async with (
        share_submission(request, 1) as owner,
        share_submission(request, 2) as other,
    ):
        assert owner.owner and other.owner and owner.outcome is not other.outcome
        async with share_submission(request, 1) as follower:
            assert not follower.owner and follower.outcome is owner.outcome
        conflict = request.model_copy(update={"query": "北京午餐30元"})
        with pytest.raises(HTTPException) as exc:
            async with share_submission(conflict, 1):
                pytest.fail("Conflicting request must not run")
        assert exc.value.status_code == 409
        assert not owner.outcome.done() and not other.outcome.done()
    assert owner.outcome.result().code == "submission_interrupted"
    async with share_submission(request, 1) as retry:
        assert retry.owner
