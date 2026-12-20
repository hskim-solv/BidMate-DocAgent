"""Optional Korean extractive comparison with subject and action checks."""

from __future__ import annotations

import re

from rag_answer import generate_answer
from rag_comparison_check import _AMOUNT, _DURATION, _field

# Reject bounds and uncertain terms before looking for a positive assertion.
_UNRESOLVED = re.compile(
    r"미정|미확정|추후|협의|별도|검토|제안|요청|가안|예정|잠정|조건부|예시|폐기된|불가|부결|취소|기각|철회|폐지|무효|예외|경우"
    r"|최소|최대|이상|이하|이내|미만|초과|상한|하한|약\d|또는|않|아니|없|미적용|한도|까지로"
)
_PAST = re.compile(r"^(?:전년|지난해|작년|종전|이전|과거|당초|기존)")
_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")
_AMOUNT_RE = re.compile(_AMOUNT)
_DURATION_RE = re.compile(_DURATION)


def _inspect(field: str, sentence: str) -> tuple[str | None, str]:
    """Return a normalized value for conflict detection, never as the displayed quote."""
    text = re.sub(r"\s+", "", sentence).rstrip(".")
    money = field == "사업 예산"
    if money:
        if "예산" not in text:
            return None, "unrelated"
        # Reject component budgets, securities and previous fiscal years.
        if not re.search(r"(?:사업(?:의|에배정된|전체의)?|총|전체|최종)예산", text):
            return None, "unrelated"
        unit = _AMOUNT_RE
    else:
        subject, action, _ = field.rsplit(" ", 2)
        subject = subject.replace(" ", "")
        if subject not in text or not (action in text or "삭제" in text or "파기" in text):
            return None, "unrelated"
        unit = _DURATION_RE

    if _PAST.match(text) and not re.search(r"변경|정정", text):
        return None, "historical"
    if _UNRESOLVED.search(text):
        return None, "uncertain"
    numbers = list(unit.finditer(text))
    if not numbers:
        return None, "no_value"
    if len(numbers) != 1:
        return None, "ambiguous"
    number = numbers[0]
    before, after = text[: number.start()], text[number.end() :]
    if re.search(r"[\d,./~+억만천백-]$", before):
        return None, "ambiguous"
    if money:
        if not re.search(
            r"예산(?:은|는|:|을|이|으로|규모는)?(?:부가(?:가치)?세(?:를)?포함(?:해)?|작년과같은)?$",
            before,
        ):
            return None, "unbound"
        if not re.fullmatch(
            r"(?:이다|입니다|(?:으?로)?(?:확정|책정|배정|편성|결정)(?:한다|했다|됐다|되었다|합니다|되었습니다)?|임)?",
            after,
        ):
            return None, "unresolved"
    else:
        if subject not in before or re.search(
            r"주기|점검|교육|계약기간|납기|유지보수", before.split(subject, 1)[1]
        ):
            return None, "unbound"
        explicit = re.search(
            re.escape(subject) + r"(?:의|은|는)?" + action + r"기간(?:은|는|:)?$", before
        )
        # Do not bind one object's number to another object in the same sentence.
        local = re.fullmatch(
            r"(?:은|는|을|를|의)?(?:[가-힣]{1,10}(?:일부터|일로부터|시점부터|후|다음날부터))?",
            before.split(subject, 1)[1],
        )
        verbal = re.fullmatch(
            r"(?:간|동안)?"
            + action
            + r"(?:한다|합니다|하여야한다|해야한다|한뒤파기한다|후삭제한다|할것)",
            after,
        )
        deletion = re.fullmatch(r"(?:이지나면|후)(?:즉시)?(?:파기|삭제)(?:한다|합니다)", after)
        if not (
            (explicit and re.fullmatch(r"(?:이다|입니다|임|으로한다)?", after))
            or (local and (verbal or deletion))
        ):
            return None, "unresolved"
    return number.group().replace(",", ""), "bound"


def resolve_candidate(field: str, candidates: list[dict]) -> tuple[dict | None, str]:
    values = {}
    blockers = []
    for chunk in candidates:
        for sentence in _BOUNDARY.split(chunk["text"]):
            sentence = sentence.strip()
            if re.search(
                r"(?:이|해당|위|그)\s*(?:수치|기간|금액|기준)", sentence
            ) and _UNRESOLVED.search(sentence):
                blockers.append("qualification")
            value, reason = _inspect(field, sentence)
            if value is not None:
                values.setdefault(value, {**chunk, "text": sentence})
            elif reason not in {"unrelated", "historical"}:
                blockers.append(reason)
    if len(values) > 1:
        return None, "conflict"
    if blockers:
        return None, blockers[0]
    if not values:
        return None, "missing"
    return next(iter(values.values())), "bound"


def compare_candidates(index: dict, result: dict) -> dict:
    """Apply a separate final verification policy without mutating the base response."""
    analysis = result["analysis"]
    if analysis["query_type"] != "comparison" or result["plan"]["retrieval_mode"] != "flat":
        raise ValueError("requires a flat comparison")
    agencies = analysis["entities"]
    field = _field(result["query"], agencies)
    by_id = {item["chunk_id"]: item for item in index["chunks"]}
    candidates = [by_id[key] for key in result["diagnostics"]["retrieved_chunk_ids"]]
    evidence, reasons = [], []
    for agency in agencies:
        choice, reason = resolve_candidate(field, [c for c in candidates if c["agency"] == agency])
        if choice is None:
            reasons.append(f"missing_comparison_field:{agency}:{reason}")
        else:
            evidence.append(choice)
    answer, text, _ = generate_answer(result["query"], analysis, evidence, not reasons, reasons)
    return {
        "answer": answer,
        "answer_text": text,
        "evidence": [by_id[c["chunk_id"]] for c in evidence],
    }
