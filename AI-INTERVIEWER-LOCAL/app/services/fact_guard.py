from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any


_NUMBER = r"-?\d+(?:[.,]\d+)?"
_UNIT = r"(?:diem|%|phan tram|kb|mb|gb|tb|byte|bytes|ms|s|giay|phut|gio)?"
_ENTITY_VALUE = re.compile(
    rf"\b(?P<entity>[a-z][a-z0-9_+-]{{0,30}})\s+"
    rf"(?:(?:duoc|dat|co|la)\s+)?(?P<value>{_NUMBER})\s*(?P<unit>{_UNIT})\b"
)
_GREATER = r"cao hon|lon hon|nhieu hon|greater than|higher than|more than|>"
_LESS = r"thap hon|nho hon|it hon|less than|lower than|fewer than|<"
_EQUAL = r"bang nhau|bang voi|bang|equal to|same as|="
_IGNORED_ENTITIES = {
    "can",
    "chiem",
    "het",
    "cau",
    "co",
    "duoc",
    "hon",
    "la",
    "mot",
    "nam",
    "so",
    "thang",
    "trong",
    "vi",
    "voi",
}


@dataclass(frozen=True, slots=True)
class FactCheck:
    status: str
    confidence: float
    reason: str = ""
    evidence: str = ""
    entities: tuple[str, ...] = ()
    verification_rule: str = ""
    evidence_quotes: tuple[str, ...] = ()
    conflict_confirmed: bool = False

    @property
    def grading_status(self) -> str | None:
        if self.status == "conflicted":
            return "contradicted" if self.conflict_confirmed else "unresolved"
        return {"supported": "met", "contradicted": "contradicted", "missing": "missing"}.get(self.status)


def split_clauses(value: str) -> list[str]:
    """Keep decimals and closed quotations together; return exact input substrings."""
    protected: list[tuple[int, int]] = []
    quoted = re.compile(r'"[^"\n]*"|(?<!\w)\x27[^\x27\n]*\x27(?!\w)|\u201c[^\u201d]*\u201d|\u2018[^\u2019]*\u2019')
    protected.extend((match.start(), match.end()) for match in quoted.finditer(value))
    protected.extend(match.span() for match in re.finditer(r"\b(?:this|self)\.[A-Za-z_]\w*\b", value))
    start, clauses = 0, []
    for match in re.finditer(r"[!?;\n]+|(?<!\d)\.|\.(?!\d)", value):
        if any(left <= match.start() < right for left, right in protected):
            continue
        clause = value[start:match.start()].strip()
        if clause:
            clauses.append(clause)
        start = match.end()
    if value[start:].strip():
        clauses.append(value[start:].strip())
    return clauses


def asserted_text(value: str) -> str:
    # Rules must not treat quoted, hypothetical or explicitly rejected claims as facts.
    clauses = split_clauses(value)
    uncertain = re.compile(
        r"\b(neu|gia su|gia thiet|sai khi noi|khong dung khi noi|phu dinh khang dinh|"
        r"if|suppose|hypothetical|false to say|wrong to say)\b"
    )
    refuted_quote = re.compile(
        r"(?:\"[^\"]*\"|'[^']*'|\u201c[^\u201d]*\u201d|\u2018[^\u2019]*\u2019)"
        r"\s*(?:la\s+)?(?:sai|khong dung|is false|is wrong)\b"
    )
    correction_prefix = re.compile(
        r"^\s*(?:(?:em|tôi|toi)\s+)?(?:xin\s+)?"
        r"(?:sửa lại|sua lai|đính chính|dinh chinh)\s*:\s*|"
        r"^\s*(?:correction|let me correct(?: myself)?|i correct myself|i meant)\s*:\s*",
        re.IGNORECASE,
    )
    return ". ".join(correction_prefix.sub("", clause, count=1) for clause in clauses
                     if not uncertain.search(plain_text(clause))
                     and not refuted_quote.search(plain_text(clause)))


def plain_text(value: str) -> str:
    value = unicodedata.normalize("NFD", value.lower())
    value = "".join(char for char in value if unicodedata.category(char) != "Mn")
    return value.replace("đ", "d").replace("−", "-")


def _number(value: str) -> float:
    normalized = value.replace(",", ".")
    return float(normalized)


def _canonical_unit(value: str) -> str:
    unit = value.strip()
    aliases = {
        "diem": "point",
        "%": "percent",
        "phan tram": "percent",
        "byte": "byte",
        "bytes": "byte",
        "bits": "bit",
        "giay": "second",
        "s": "second",
        "phut": "minute",
        "gio": "hour",
    }
    return aliases.get(unit, unit)


def extract_entity_values(value: str) -> dict[str, tuple[float, str]]:
    facts: dict[str, tuple[float, str]] = {}
    ambiguous = set()
    for match in _ENTITY_VALUE.finditer(plain_text(value)):
        entity = match.group("entity").strip()
        if entity in _IGNORED_ENTITIES:
            continue
        observation = (_number(match.group("value")), _canonical_unit(match.group("unit")))
        if entity in facts and observation != facts[entity]:
            ambiguous.add(entity)
        facts[entity] = observation
    for entity in ambiguous:
        del facts[entity]
    return facts


# Keep the input count attached to its result. One question may ask for several counts.
_COUNTED_ITEM = r"(?P<count>[0-9]+)\s+(?P<item>[a-z]+(?: [a-z]+){0,3}?)"
_MEASURE = re.compile(_COUNTED_ITEM + r" (?:(?P<modifier>khong|chua|luon|co the|co le|se) )?"
                      r"(?:can|chiem|het) (?P<amount>[0-9]+) (?P<unit>bytes?|bits?|ms|giay)"
                      r"(?:, (?:tang )?gap (?P<factor>doi|hai lan|ba lan)"
                      r"(?: dung luong cua (?P<relative_count>[0-9]+) (?P<relative_item>[a-z]+(?: [a-z]+){0,3}))?)?")
_COUNT_ABSTENTION = re.compile(r"(?:voi )?" + _COUNTED_ITEM + r" (?:thi )?(?:em |toi )?(?:khong|chua) (?:biet|nho)")
_MEASURE_SCALES = {"bit": ("storage", 1), "byte": ("storage", 8),
                   "ms": ("time", 1), "second": ("time", 1000)}

# Only fully parsed social remarks can be set aside. Unrecognized prose can still
# express a calculation, an analogy, a correction or a reference to an earlier value.
_ACTIVITY = r"(?:nghe nhac|di dao|choi the thao|da bong|doc sach|xem phim|di bo)"
_TIME_OF_DAY = r"(?:(?:vao )?(?:cuoi tuan|buoi sang|buoi chieu|buoi toi))"
_SOCIAL_REMARK = re.compile(
    rf"(?:(?:em|toi|minh) (?:rat )?thich {_ACTIVITY}(?:(?:, | va ){_ACTIVITY})*(?: {_TIME_OF_DAY})?"
    rf"|(?:(?:hom nay|hom qua|cuoi tuan) )?(?:thoi tiet|troi) (?:kha |rat )?(?:dep|nang|mua|mat me)"
    rf"|(?:em |toi )?(?:xin chao|cam on)(?: thay| co| thay co)?)"
)


_DIGITS_VI = dict(zip("không một hai ba bốn năm sáu bảy tám chín".split(), range(10)))
_DIGITS_VI.update({"mốt": 1, "tư": 4, "lăm": 5})
_ONE_VI = "|".join(_DIGITS_VI)
_HUNDREDS_VI = re.compile(
    rf"(?:(?P<h>{_ONE_VI}) trăm(?: (?:lẻ |linh )?)?)?"
    rf"(?:(?P<ten>mười)|(?P<t>{_ONE_VI}) mươi)?(?: ?(?P<u>{_ONE_VI}))?"
)
_SPOKEN_FIELD = re.compile(
    rf"(?P<prefix>^|\b(?:với|cần|chiếm|hết|dung lượng của) )"
    rf"(?P<number>(?:{_ONE_VI}|mười|mươi|trăm|lẻ|linh|nghìn|ngàn)"
    rf"(?: (?:{_ONE_VI}|mười|mươi|trăm|lẻ|linh|nghìn|ngàn))*)(?= )"
)


def _measure_text(clause: str) -> str:
    def replace(match):
        groups = re.split(r" (?:nghìn|ngàn)(?: |$)", match["number"])
        if len(groups) > 2:
            return match[0]
        number = 0
        for group in groups:
            digits = _HUNDREDS_VI.fullmatch(group)
            if not digits or group.endswith((" lẻ", " linh")):
                return match[0]
            number = number * 1000 + 100 * _DIGITS_VI.get(digits["h"], 0)
            number += 10 * (1 if digits["ten"] else _DIGITS_VI.get(digits["t"], 0))
            number += _DIGITS_VI.get(digits["u"], 0)
        return match["prefix"] + str(number)

    return plain_text(_SPOKEN_FIELD.sub(replace, unicodedata.normalize("NFC", clause.lower())))


def check_quantity_point(point: str, answer: str) -> FactCheck | None:
    required = _MEASURE.fullmatch(_measure_text(point.strip(" .")))
    if not required or required["modifier"]:
        return None
    unknown = FactCheck("unknown", 0, verification_rule="quantity:unparsed_scope")
    if "?" in answer:
        return unknown
    outcomes = []
    abstention = ""
    previous = None
    previous_clause = ""
    linked = {}
    measured_values = {}
    inferred_baselines = set()
    explicit_ratio_clause = ""
    social_remarks = []
    clauses = split_clauses(answer)
    for clause in clauses:
        text = _measure_text(clause)
        if _SOCIAL_REMARK.fullmatch(text):
            social_remarks.append(clause)
            continue
        measured = _MEASURE.fullmatch(text)
        baseline, baseline_clause = previous, previous_clause
        previous, previous_clause = measured, clause
        target = measured or _COUNT_ABSTENTION.fullmatch(text)
        if not target:
            return unknown
        target_key = target["count"].lstrip("0"), target["item"]
        value = ((measured["amount"].lstrip("0"), _canonical_unit(measured["unit"]))
                 if measured and measured["modifier"] in {None, "luon"} else None)
        measured_values.setdefault(target_key, {}).setdefault(value, clause)
        if target["count"].lstrip("0") != required["count"].lstrip("0"):
            continue
        if target["item"] != required["item"]:
            if target["item"].startswith(required["item"] + " "):
                return unknown
            continue
        if not measured:
            abstention = clause
            continue
        same_unit = _canonical_unit(measured["unit"]) == _canonical_unit(required["unit"])
        if not same_unit:
            return unknown
        correct = measured["amount"].lstrip("0") == required["amount"].lstrip("0")
        if measured["modifier"] == "khong":
            if not correct or measured["factor"]:
                return unknown
            correct = False
        elif measured["modifier"] not in {None, "luon"}:
            return unknown
        if correct and required["factor"]:
            if not measured["factor"]:
                return unknown
            relative = measured["relative_count"], measured["relative_item"]
            if relative == (None, None) and required["relative_count"]:
                if (not baseline or baseline["modifier"] not in {None, "luon"}
                        or _canonical_unit(baseline["unit"]) != _canonical_unit(measured["unit"])
                        or len(measured["amount"]) > 16 or len(baseline["amount"]) > 16):
                    return unknown
                factor = 3 if measured["factor"] == "ba lan" else 2
                if int(baseline["amount"]) * factor != int(measured["amount"]) or not int(baseline["amount"]):
                    return unknown
                relative = baseline["count"], baseline["item"]
                inferred_baselines.add((baseline["count"].lstrip("0"), baseline["item"]))
                linked[clause] = baseline_clause
            count, item = relative
            if ((required["relative_count"] or "").lstrip("0") != (count or "").lstrip("0")
                    or required["relative_item"] != item):
                return unknown
            correct = (required["factor"] == "ba lan") == (measured["factor"] == "ba lan")
            if correct and measured["relative_count"]:
                explicit_ratio_clause = clause
        outcomes.append((correct, clause))
    if any(len(measured_values[key]) != 1 for key in inferred_baselines):
        return unknown
    if explicit_ratio_clause:
        # A named baseline may appear before or after the ratio in a spoken answer.
        key = required["relative_count"].lstrip("0"), required["relative_item"]
        dimension, scale = _MEASURE_SCALES[_canonical_unit(required["unit"])]
        factor = 3 if required["factor"] == "ba lan" else 2
        ambiguous = False
        for value, source in measured_values.get(key, {}).items():
            if value is None or len(value[0]) > 16 or len(required["amount"]) > 16:
                ambiguous = True
                continue
            amount, unit = value
            other_dimension, other_scale = _MEASURE_SCALES[unit]
            if other_dimension != dimension:
                ambiguous = True
                continue
            if int(amount or "0") * other_scale * factor != int(required["amount"]) * scale:
                return FactCheck("conflicted", .99, "Tỉ lệ nêu ra trái với hai số liệu trong câu trả lời.",
                                 explicit_ratio_clause, verification_rule="quantity:ratio",
                                 evidence_quotes=(source, explicit_ratio_clause), conflict_confirmed=True)
            linked[explicit_ratio_clause] = source
        if ambiguous:
            return unknown
    if not outcomes:
        if social_remarks and len(social_remarks) == len(clauses):
            return FactCheck("missing", .99, "Câu trả lời chỉ gồm lời ngoài lề và chưa nêu đại lượng được hỏi.",
                             social_remarks[0], verification_rule="quantity:no_measurement",
                             evidence_quotes=tuple(social_remarks))
        return FactCheck("missing", .99, "Người trả lời chưa biết giá trị ở trường hợp này.", abstention,
                         verification_rule="quantity:abstention") if abstention else unknown
    if abstention:
        return unknown
    correct, quote = outcomes[0]
    if any(other != correct for other, _ in outcomes):
        return FactCheck("conflicted", .99, "Có hai giá trị trái nhau cho cùng một đối tượng.", quote,
                         evidence_quotes=tuple(dict.fromkeys(c for _, c in outcomes)), conflict_confirmed=True,
                         verification_rule="quantity:count")
    return FactCheck("supported" if correct else "contradicted", .99,
                     "Đối chiếu số lượng, đối tượng và đơn vị của tiêu chí.", quote, verification_rule="quantity:count",
                     evidence_quotes=(linked[quote], quote) if quote in linked else ())


def _compare(left: float, right: float) -> str:
    if abs(left - right) < 1e-9:
        return "="
    return ">" if left > right else "<"


def _claimed_comparisons(answer: str, entities: list[str]) -> list[tuple[str, str, str, str]]:
    if len(entities) < 2:
        return []
    alternatives = "|".join(re.escape(item) for item in sorted(entities, key=len, reverse=True))
    pattern = re.compile(
        rf"\b(?P<left>{alternatives})\b[^.!?\n]{{0,28}}?"
        rf"(?P<op>>=|<=|!=|{_GREATER}|{_LESS}|{_EQUAL})"
        rf"[^.!?\n]{{0,28}}?\b(?P<right>{alternatives})\b"
    )
    comparisons: list[tuple[str, str, str, str]] = []
    normalized = plain_text(answer)
    for match in pattern.finditer(normalized):
        op_text = match.group("op")
        if re.fullmatch(_GREATER, op_text):
            relation = ">"
        elif re.fullmatch(_LESS, op_text):
            relation = "<"
        else:
            relation = "="
        if op_text in {">=", "<=", "!="}:
            relation = op_text
        prefix = normalized[match.start():match.start("op")]
        if re.search(r"\b(khong|not|never)\b", prefix):
            relation = {">": "<=", "<": ">=", "=": "!=",
                        "<=": ">", ">=": "<", "!=": "="}[relation]
        comparisons.append(
            (match.group("left"), relation, match.group("right"), match.group(0))
        )
    return comparisons


def _negated_rubric_point(point: str, answer: str) -> str:
    normalized_point = plain_text(point).strip(" .")
    normalized_answer = plain_text(asserted_text(answer))
    if " la " in normalized_point:
        left, right = normalized_point.split(" la ", 1)
        pattern = re.compile(
            rf"\b{re.escape(left)}\s+(?:khong|chua)\s+"
            rf"(?:phai\s+)?(?:la\s+)?{re.escape(right)}\b"
        )
        match = pattern.search(normalized_answer)
        if match:
            return match.group(0)
    for copula in (" is ", " are "):
        if copula in normalized_point:
            left, right = normalized_point.split(copula, 1)
            pattern = re.compile(
                rf"\b{re.escape(left)}{copula}(?:not|never)\s+{re.escape(right)}\b"
            )
            match = pattern.search(normalized_answer)
            if match:
                return match.group(0)
    return ""


def _relation_holds(relation: str, actual: str) -> bool:
    return actual in {">": {">"}, "<": {"<"}, "=": {"="},
                      "<=": {"<", "="}, ">=": {">", "="}, "!=": {"<", ">"}}[relation]


def check_rubric_point(question: dict[str, Any], answer: str, point: str) -> FactCheck:
    """Return only facts attributable to this point, never a whole-answer grade."""
    from app.services.course_verifier import check_course_point
    from app.services.dsa_rubric import check_structured_point
    from app.services.traversal_facts import check_traversal_point
    if measured := check_quantity_point(point, answer):
        return measured
    structured = check_structured_point(question, answer, point)
    if structured.verification_rule:
        return structured
    traversal = check_traversal_point(question, answer, point)
    if traversal.status != 'unknown':
        return traversal
    course_check = check_course_point(answer, point, question=question)
    if course_check.status != "unknown" or course_check.verification_rule.endswith(":unparsed_scope"):
        return course_check
    evidence = _negated_rubric_point(point, answer)
    normalized_point = plain_text(point).strip(" .")
    clauses = split_clauses(plain_text(asserted_text(answer)))
    explicit_rejection = [clause for clause in clauses if clause in {
        f"khong dung la {normalized_point}", f"it is false that {normalized_point}",
        f"toi phu dinh khang dinh sau: {normalized_point}"}]
    if explicit_rejection:
        evidence = explicit_rejection[0]
    if evidence:
        if any(clause.startswith(normalized_point) for clause in clauses):
            originals = {plain_text(clause).strip(" ."): clause for clause in split_clauses(answer)}
            confirmed = ("?" not in answer and normalized_point in clauses
                         and normalized_point in originals and evidence in originals)
            return FactCheck("conflicted", .99 if confirmed else 0.0,
                             "Cùng một ý vừa được khẳng định vừa bị phủ định.", evidence,
                             evidence_quotes=(originals[normalized_point], originals[evidence]) if confirmed else (),
                             conflict_confirmed=confirmed)
        return FactCheck("contradicted", 0.99,
                         f"Câu trả lời phủ định trực tiếp tiêu chí: {point}.", evidence)

    # A complete, asserted subject-copula-predicate relation is stronger than token overlap.
    # Never recover a mere substring, a hypothetical, or a relation with an ambiguous tail.
    for copula in (" la ", " is ", " are "):
        if copula not in normalized_point:
            continue
        subject, predicate = normalized_point.split(copula, 1)
        if re.search(r"\b(khong|chua|not|never|va|and|hoac|or)\b", predicate):
            continue
        candidates = [fragment for clause in split_clauses(plain_text(asserted_text(answer)))
                      for fragment in re.split(r"(?<!\d),|,(?!\d)|\s+va\s+|\s+and\s+", clause)]
        candidates = [re.sub(r"^(?:tuy nhien|nhung|con|however|but)\s+", "", clause.strip())
                      for clause in candidates]
        relevant = [clause for clause in candidates if clause.startswith(subject + copula)]
        if not relevant:
            continue
        exact_relation = re.compile(re.escape(subject + copula + predicate))
        if len(relevant) == len(candidates) and all(exact_relation.fullmatch(clause) for clause in relevant):
            return FactCheck("supported", 0.99,
                             "Phát biểu khẳng định đúng quan hệ chủ thể và thuộc tính trong tiêu chí.", relevant[0])

    expected = extract_entity_values(f"{question.get('question', '')} {question.get('reference_answer', '')}")
    entities = [entity for entity in expected if re.search(rf"\b{re.escape(entity)}\b", normalized_point)]
    if not entities:
        return FactCheck("unknown", 0.0)
    asserted = asserted_text(answer)
    for entity, (value, unit) in extract_entity_values(asserted).items():
        if entity not in entities:
            continue
        original, original_unit = expected[entity]
        if (not unit or not original_unit or unit == original_unit) and abs(value - original) > 1e-9:
            return FactCheck("contradicted", 0.99,
                             f"Giá trị của {entity} là {value:g}, khác dữ kiện {original:g}.",
                             f"{entity} {value:g} {unit}".strip(), (entity,))
    desired = _claimed_comparisons(point, entities)
    if not desired:
        return FactCheck("unknown", 0.0)
    claims = _claimed_comparisons(asserted, entities)
    judgments = []
    for left, relation, right, quote in claims:
        if not any({left, right} == {a, b} for a, _, b, _ in desired):
            continue
        left_value, left_unit = expected[left]
        right_value, right_unit = expected[right]
        if left_unit and right_unit and left_unit != right_unit:
            continue
        judgments.append((_relation_holds(relation, _compare(left_value, right_value)), quote))
    if len({correct for correct, _ in judgments}) > 1:
        originals = {plain_text(clause).strip(): clause for clause in split_clauses(answer)}
        confirmed = "?" not in answer and all(quote.strip() in originals for _, quote in judgments)
        quotes = tuple(dict.fromkeys(originals[quote.strip()] for _, quote in judgments)) if confirmed else ()
        return FactCheck("conflicted", .995 if confirmed else 0.0,
                         "Các quan hệ so sánh trong câu trả lời không nhất quán.",
                         quotes[0] if quotes else "", tuple(entities),
                         evidence_quotes=quotes, conflict_confirmed=confirmed)
    if not judgments:
        return FactCheck("unknown", 0.0)
    # This narrow rule can establish a single numeric comparison, not a compound criterion.
    if len(desired) != 1 or re.search(r"\b(va|and|dong thoi)\b", normalized_point):
        return FactCheck("unknown", 0.0)
    correct, quote = judgments[0]
    if any(not any(plain_text(clause).strip() == claim[3].strip() for claim in claims)
           for clause in split_clauses(asserted)):
        return FactCheck("unknown", 0, "Cần kiểm tra phần giải thích ngoài quan hệ so sánh đã nhận dạng.")
    return FactCheck("supported" if correct else "contradicted", 0.995,
                     "Đối chiếu quan hệ với dữ kiện số trong đề.", quote, tuple(entities))


def analyze_fact_consistency(question: dict[str, Any], answer: str) -> FactCheck:
    checks = [check_rubric_point(question, answer, str(point))
              for point in question.get("key_points") or []]
    for check in checks:
        if check.status == "contradicted":
            return check
    if checks and all(check.status == "supported" for check in checks):
        return checks[0]
    return FactCheck(status="unknown", confidence=0.0)


def contradiction_evaluation(
    question: dict[str, Any], answer: str, check: FactCheck
) -> dict[str, Any]:
    from app.services.evaluator import _compose_result

    assessments = []
    for point in question.get("key_points") or []:
        scoped = check_rubric_point(question, answer, point)
        status = {"supported": "met", "contradicted": "contradicted"}.get(scoped.status, "unresolved")
        assessments.append({"point": point, "status": status,
                            "reason": scoped.reason, "evidence_quote": scoped.evidence,
                            "needs_review": status == "unresolved"})
    return _compose_result(question, assessments, evaluator="factguard-v1",
                           confidence=check.confidence, review_required=True)
