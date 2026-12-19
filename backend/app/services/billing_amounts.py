"""Normalize explicit RMB amounts without interpreting unrelated dates or counts."""
import re

from fastapi import HTTPException


_DIGITS = "零一二三四五六七八九"
_CN = _DIGITS + "〇两十百千万亿"
_DIGIT = r"[零〇一二两三四五六七八九0-9]"
# A single digit after 块 denotes jiao. Do not swallow the next line item.
_PRICE = re.compile(
    rf"(?<![\d.{_CN}])(?P<whole>[{_CN}]+(?:点[{_CN}]+)?|\d+(?:\.\d+)?)\s*"
    rf"(?P<unit>元|块)(?:(?P<jiao>{_DIGIT})[角毛](?:(?P<fen>{_DIGIT})分)?"
    rf"|(?P<cents>{_DIGIT})分|(?P<short>{_DIGIT})(?![{_CN}\d元块.]))?"
)
_CURRENCY = re.compile(r"[¥￥]\s*(\d+(?:\.\d+)?)(?![\d.]|\s*[元块])")
_UNITS = {"十": 10, "百": 100, "千": 1000}


def _digit(char: str) -> int:
    return int(char) if char.isdecimal() else _DIGITS.index(char)


def _whole(value: str) -> int:
    if value.isdecimal():
        return int(value)
    if len(value) == 1 and value in _DIGITS:
        return _digit(value)
    # Reject ambiguous abbreviations such as 一百二, or malformed unit order.
    total, previous, pending = 0, 10000, None
    zero = False
    for char in value:
        if char == "零":
            if not total or zero or pending is not None:
                raise ValueError
            zero = True
        elif char in _DIGITS:
            if pending is not None:
                raise ValueError
            pending = _digit(char)
        else:
            unit = _UNITS.get(char)
            if not unit or unit >= previous or (pending is None and not (unit == 10 and not total)):
                raise ValueError
            total += (pending or 1) * unit
            previous, pending, zero = unit, None, False
    if (pending is not None and previous > 10 and not zero) or (zero and pending is None):
        raise ValueError
    return total + (pending or 0)


def _price(match: re.Match) -> str:
    value = match["whole"].replace("两", "二").replace("〇", "零")
    whole, _, fraction = value.replace("点", ".").partition(".")
    extra = match["jiao"] or match["fen"] or match["cents"] or match["short"]
    if extra and (fraction or (match["short"] and match["unit"] != "块")):
        raise ValueError
    if extra:
        fraction = (match["jiao"] or match["short"] or "0") + (match["fen"] or match["cents"] or "0")
    if len(fraction) > 2:
        raise ValueError
    digits = "".join(str(_digit(c)) for c in fraction.replace("〇", "零").replace("两", "二"))
    return str(_whole(whole)) + ("." + digits if digits else "") + "元"


def normalize_money(query: str) -> str:
    query = re.sub(r"(?<=\d),(?=\d{3}(?:[,.\s]|元|块|$))", "", query)
    try:
        query = _PRICE.sub(_price, query).replace("元钱", "元")
        query = _CURRENCY.sub(r"\1元", query)
    except ValueError:
        raise HTTPException(400, "请用数字和元明确标出每笔金额，最多保留两位小数") from None
    if re.search(rf"[{_CN}]\s*[元块]|\d元(?:半|[零〇一二两三四五六七八九十\d]+[角毛分])", query):
        raise HTTPException(400, "请确认每笔消费的完整金额")
    return query
