from copy import deepcopy

import pytest

from evaluation.conversations_live import GENERALIZATION, check, load_cases


def test_independent_conversation_sets():
    baseline = load_cases()
    cases = load_cases(GENERALIZATION)
    assert len(baseline) == 34 and len(cases) == 36
    assert sum(len(c["turns"]) for c in cases) == 54
    assert {c["group"] for c in cases} == {"spoken", "batch", "reference", "revision", "guard"}


@pytest.mark.parametrize(("status", "reply", "write", "failures"), [
    ("success", "本次总计 48.00元", False, []),
    ("success", "这趟一共花了48元", False, []),
    ("success", "已完成", False, ["total"]),
    ("success", "合计480元", False, ["total"]),
    ("clarification", "合计48元", False, ["status"]),
    ("success", "合计48元", True, ["receipts", "unexpected_write"]),
])
def test_read_only_total(status, reply, write, failures):
    before = dict(bills=[], receipts=[], plans=0, drafts=[], trips=[], cities=[])
    after = deepcopy(before)
    if write:
        after["receipts"].append("额外回执")
    result = dict(status=status, message=reply)
    assert check({"no_write": True, "total": "48"}, {**before, "receipts": 0},
                 200, result, before, after, None) == failures
