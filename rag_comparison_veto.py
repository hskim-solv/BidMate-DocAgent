"""Veto unsupported base claims without creating replacement claims or changing retrieval."""

from __future__ import annotations

import re
import unicodedata

from rag_answer import generate_answer
from rag_comparison_check import _field

_MONEY = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:만|억)?원")
_PERIOD = re.compile(r"\d+(?:일|개월|년)")
_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_UNCERTAIN = re.compile(
    r"통과시|확정전|조정될|협상|협의|추후|미정|미확정|가안|잠정|심의|검토|예정|예시|추정|추산|요청|계획안|보류|미공개|비공개"
    r"|한도|최대|최소|적어도|이상|이하|초과|이내|미만|넘지|약\d|내외|상한|하한|범위|따라서결정"
    r"|취소|무효|기각|부결|철회|폐지|아니|아닌|아님|한다는|않|없|못|조건부|경우|예외|가능|할수있|제안(?:액|금액|한|하)"
    r"|안으로|가정|변경전|종전|지난해|전년도|기존|당초|최초공고|작년|참고|시범|초안|후보|산정중|별도|또는"
)
_COMPONENT = re.compile(
    r"부문|항목|사업중|예산중|예산의일부|예산에서|분담금|보증금|선급금|인건비|잔액|세부예산|항목별"
)


def _normal(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def _fact(field: str, sentence: str) -> tuple[str, str | None]:
    text = _normal(sentence)
    if field == "사업 예산":
        if not ("예산" in text and ("사업" in text or "총예산" in text or "전체예산" in text)):
            return "other", None
        if _COMPONENT.search(text):
            return "component", None
        number = _MONEY
    else:
        target, action, _ = field.rsplit(" ", 2)
        target = _normal(target)
        if target not in text or not any(a in text for a in (action, "폐기", "파기", "삭제")):
            return "other", None
        number = _PERIOD
    if _UNCERTAIN.search(text) or re.search(r"\d(?:\.\d+)?[~∼–-]\d", text):
        return "qualified", None
    values = list(number.finditer(text))
    if len(values) != 1:
        return "ambiguous", None
    value = values[0]
    before = text[: value.start()]
    if re.search(r"[\d,./~+억만천백-]$", before):
        return "partial_number", None
    if field == "사업 예산":
        if not re.search(
            r"(?:사업|전체|총)(?:의|에|으로|에배정된)?(?:총)?예산|사업에\d[\d,]*(?:만|억)?원의예산",
            text,
        ):
            return "scope", None
        if "예산" in before and re.search(
            r"비는|비로|비용|제외한|보조금|세금|할인|부담금|나머지", before.rsplit("예산", 1)[1]
        ):
            return "scope", None
    else:
        if target not in before:
            return "scope", None
        gap = before.split(target, 1)[1]
        if re.search(
            r"점검|주기|계약기간|통지|납기|신청기간|대신|하고|지우고|제외|[,;]|(?:은|는|을|를).+(?:은|는|을|를)$",
            gap,
        ):
            return "scope", None
        if action + "기간" not in before and not re.match(
            r"(?:간|동안|이지나면|후|의기간동안)?(?:즉시)?(?:" + action + r"|파기|삭제|폐기)",
            text[value.end() :],
        ):
            return "unbound", None
    return "asserted", value.group().replace(",", "")


def _check_claim(field: str, agency: str, claims: list[dict], candidates: list[dict]):
    own = [c for c in claims if c["target"] == agency]
    if len(own) != 1 or len(own[0]["citations"]) != 1:
        return None, "no_claim"
    claim = own[0]
    ref = claim["citations"][0]
    quote = claim["claim"]
    source = next((c for c in candidates if c["chunk_id"] == ref.get("chunk_id")), None)
    if (
        not source
        or ref.get("doc_id") != source["doc_id"]
        or ref.get("agency") != agency
        or quote not in claim["support"]
        or claim["support"] not in source["text"]
        or quote not in [s.strip() for s in _SPLIT.split(source["text"])]
    ):
        return None, "source_mismatch"
    reason, value = _fact(field, quote)
    if value is None:
        return None, reason
    for chunk in candidates:
        for sentence in _SPLIT.split(chunk["text"]):
            state, other = _fact(field, sentence)
            if other is not None and other != value:
                return None, "conflict"
            if state not in {"other", "component", "asserted"}:
                return None, "unresolved_context"
            if re.search(
                r"(?:이|그|해당|위)(?:수치|기간|금액|기준|조항|문구|내용|규정)", _normal(sentence)
            ) and _UNCERTAIN.search(_normal(sentence)):
                return None, "qualification"
    return source, "kept"


def veto_claims(index: dict, base: dict) -> dict:
    analysis = base["analysis"]
    if analysis["query_type"] != "comparison" or base["plan"]["retrieval_mode"] != "flat":
        raise ValueError("requires flat comparison")
    agencies = analysis["entities"]
    field = _field(base["query"], agencies)
    by_id = {c["chunk_id"]: c for c in index["chunks"]}
    ranked = [by_id[i] for i in base["diagnostics"]["retrieved_chunk_ids"]]
    kept, reasons = [], []
    claims = base["answer"]["claims"]
    for agency in agencies:
        source, reason = _check_claim(
            field, agency, claims, [c for c in ranked if c["agency"] == agency]
        )
        if source is None:
            reasons.append(f"missing_comparison_field:{agency}:{reason}")
        else:
            kept.append(source)
    if not reasons:
        return {"answer": base["answer"], "answer_text": base["answer_text"], "evidence": kept}
    # Only render the remaining original claims. A rendering change fails closed.
    answer, text, _ = generate_answer(base["query"], analysis, kept, False, reasons)
    if any(c not in claims for c in answer["claims"]):
        raise ValueError("veto cannot add a new claim")
    return {"answer": answer, "answer_text": text, "evidence": kept}
