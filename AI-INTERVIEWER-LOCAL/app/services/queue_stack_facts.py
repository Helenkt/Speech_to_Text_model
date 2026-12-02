"""Verify access order from complete, attributed clauses in a practice transcript."""
from __future__ import annotations

from dataclasses import dataclass
import re

from app.services.course_verifier import parse_course_fact
from app.services.fact_guard import FactCheck, plain_text, split_clauses
from app.services.grading_semantics import abstention_target, correction_body


SUBJECTS = {"queue": "queue", "hang doi": "queue", "stack": "stack", "ngan xep": "stack"}
ALIAS = r"queue|hang doi|stack|ngan xep"
HEAD = re.compile(rf"(?:(?:o|ve|a|the) )?({ALIAS})\b[,\s]*(.*)")
MENTION = re.compile(rf"\b(?:{ALIAS})\b")
BOUNDARY = re.compile(
    rf"(?:,\s*(?:con\s+)?|\s+(?:con|va|and|while)\s+|(?:(?<=fifo)|(?<=lifo)|(?<=first out))\s+)"
    rf"(?=(?:(?:o|ve|a|the) )?(?:{ALIAS})\b)"
)
CORRECTION = re.compile(
    rf"^(?:(?:em|toi|minh) )?(?:xin )?(?:dinh chinh|sua lai|correction|i meant)"
    rf"(?::\s*|\s+(?=(?:{ALIAS})\b))"
)
RETRACT_SUBJECT = re.compile(rf"^(?:(?:em|toi|minh) )?rut lai (?:y|phan) (?:noi )?ve ({ALIAS}),\s*")
REJECT_PREVIOUS = re.compile(rf"(?:y|menh de) ({ALIAS}) (?:o tren|truoc do) (?:la )?(?:sai|khong dung)")
BLANKET_REJECTION = re.compile(r"^(?:tat ca|toan bo) (?:noi dung|vi du|menh de) sau(?: day)? deu sai:\s*")
TRAILING_REJECTION = re.compile(
    r",\s*(?:nhung )?(?P<scope>y dau|y thu hai|hai (?:y|menh de|vi du) nay|ca hai)"
    r" (?:deu |la )?(?:sai|khong dung)$"
)
SCOPE_REFERENCE = re.compile(
    r"\b(?:ca hai|doan tren|cau tren|phan tren|y truoc|phan truoc|cau truoc|vua noi|cai kia|"
    r"phan con lai|tru khi|except|both|above|previous|the other one)\b"
)
FIRST = r"truoc|dau tien|som nhat|som hon|som"
LAST = r"sau|sau cung|cuoi|cuoi cung|muon nhat|muon hon|muon"
ENTER = r"them vao|dua vao|dua len|bo vao|bo vo|dat vao|dat len|vao"
EXIT = r"lay(?: ra| xuong)?|nhac(?: ra| xuong)?|phuc vu|mua(?: ve)?"
DESCRIPTION = re.compile(
    rf"(?:thi[ ,]+)?(?:(?:ai|nguoi|phan tu|cai|dia|quyen)(?: ma (?:minh|em|ta))? )?"
    rf"(?:moi )?(?:duoc )?(?:den|toi|de len|{ENTER}) (?P<position>{FIRST}|{LAST})(?: a)?[,\s]+"
    rf"(?:cai do |nguoi do )?(?:thi )?(?:se )?(?:duoc )?(?:{EXIT}) (?:dau tien|truoc)"
)
ANALOGY = re.compile(
    r"(?:giong(?: nhu)?|nhu) (?:mot )?(?:xep hang(?: mua ve)?|hang(?: nguoi)?(?: mua ve)?|chong (?:dia|sach)),\s*(.+)"
)
OPERATIONS = re.compile(r"(?:co (?:hai )?)?(?:thao tac )?(?:enqueue va dequeue|push va pop)")
NO_KNOWLEDGE = re.compile(r"(?:(?:em|toi|minh) )?(?:khong|chua) (?:biet|nho)(?: gi| phan nay)?|(?:em|toi|minh) quen")
STUDY_CONTEXT = re.compile(
    r"(?:em|toi|minh) (?:(?:da )?hoc (?:hai cau truc nay|chu de nay|phan nay) (?:o|trong) "
    r"(?:chuong|bai) (?:dau|[0-9]+)(?:,\s*luc do (?:em )?con lam bai tap(?: ve (?:mang|danh sach))?)?"
    r"|(?:hay |thuong )?nho lai bang vi du (?:trong lop|trong sach))"
)
PAIR = re.compile(
    r"(?:thi )?(enqueue|push|them|dua|bo) ([a-z0-9]) (?:truoc|roi) ([a-z0-9]),\s*"
    r"(dequeue|pop|lay|lay ra)(?: se)?(?: lay)? ([a-z0-9]) truoc"
)
SEQUENCE = r"[a-z0-9](?:(?:,\s*|\s+(?:roi|va)\s+)[a-z0-9]){1,5}"
SHARED_INPUT = re.compile(rf"(?:(?:em|toi|minh) )?(?:cho|them|dua|bo) ({SEQUENCE})(?: vao ca hai)?")
OUTPUT = re.compile(rf"(?:tra|lay|lay ra) (?:(?P<sequence>{SEQUENCE})|(?P<first>[a-z0-9]) truoc)")
ENGLISH_ORDER = r"the (oldest|newest|first inserted|last inserted) (?:item|element) (?:leaves|comes out of) (?:a |the )?(queue|stack) first"
QUEUE_EXAMPLE = re.compile(
    rf"(?:(?:em|toi|minh) )?xep (?:khach|nguoi) vao hang (?:theo thu tu )?({SEQUENCE}),\s*"
    r"nguoi ([a-z0-9]) duoc (?:phuc vu|giai quyet) truoc"
)


@dataclass(frozen=True)
class Assertion:
    order: str
    affirmed: bool = True


def _simple_order(subject: str, body: str) -> str | None:
    body = re.sub(r"^(?:thi[ ,]+|moi la )?(?:(?:cung|lai|also) )?", "", body)
    body = re.sub(r"\bfirst in,? first out\b", "fifo", body)
    body = re.sub(r"\blast in,? first out\b", "lifo", body)
    if fact := parse_course_fact(f"{subject} {body}"):
        if fact.kind == "access_order":
            return fact.value
    if re.fullmatch(r"(?:giu|bao toan) (?:dung|nguyen) thu tu (?:duoc )?(?:them|dua) vao", body):
        return "fifo"
    if order := re.fullmatch(r"lay (?:cai|phan tu) (?:duoc )?(?:them )?vao (truoc|sau) (?:ra )?truoc", body):
        return "fifo" if order[1] == "truoc" else "lifo"
    if re.fullmatch(r"lay (?:cai|phan tu) (?:vua|moi) (?:duoc )?(?:them )?vao (?:ra )?(?:dau tien|truoc)", body):
        return "lifo"
    if recency := re.fullmatch(r"lay (?:cai|phan tu) (moi|cu) nhat (?:ra )?truoc", body):
        return "lifo" if recency[1] == "moi" else "fifo"
    if restated := re.fullmatch(r"([^,]+), giu (?:(?:dung|nguyen) )?thu tu (?:duoc )?(?:them|dua) vao", body):
        if _simple_order(subject, restated[1]) == "fifo":
            return "fifo"
    if analogy := ANALOGY.fullmatch(body):
        body = analogy[1]
    if description := DESCRIPTION.fullmatch(body):
        return "fifo" if re.fullmatch(FIRST, description["position"]) else "lifo"
    if conditional := re.fullmatch(
        rf"(?:(?:la|thi) )?(?:(?:phan tu|cai) )?(?:den|toi|(?:duoc )?(?:dua |them )?vao) ({FIRST}|{LAST})"
        rf" (?:thi )?(?:se )?(?:duoc )?(?:{EXIT}) (?:truoc|dau tien)", body,
    ):
        return "fifo" if re.fullmatch(FIRST, conditional[1]) else "lifo"
    if endpoints := re.fullmatch(
        r"(?:nhan|them|dua|chen) phan tu(?: moi)? (?:vao|o) (dau|cuoi) hang (?:roi|va) "
        r"lay phan tu (?:o|tu) (dau|cuoi) hang(?: ra)?", body,
    ):
        return "fifo" if endpoints[1] != endpoints[2] else "lifo"
    if re.fullmatch(r"lay phan tu cu nhat ra truoc(?: de giu nguyen thu tu dua vao)?", body):
        return "fifo"
    if re.fullmatch(rf"uu tien phan tu moi (?:duoc )?(?:{ENTER}) vi no den (?:{LAST}),\s*nen lay phan tu do truoc", body):
        return "lifo"
    return None


def _output_order(inputs: list[str], body: str) -> str | None:
    output = OUTPUT.fullmatch(body)
    if not output or len(set(inputs)) != len(inputs):
        return None
    if output["first"]:
        if output["first"] == inputs[0]:
            return "fifo"
        if output["first"] == inputs[-1]:
            return "lifo"
        return "other" if output["first"] in inputs else None
    emitted = re.findall(r"\b[a-z0-9]\b", output["sequence"])
    if emitted == inputs:
        return "fifo"
    if emitted == inputs[::-1]:
        return "lifo"
    return "other" if sorted(emitted) == sorted(inputs) else None


def _assertions(subject: str, body: str, previous: tuple[str, list[Assertion]] | None,
                inputs: list[str] | None) -> list[Assertion] | None:
    if order := _simple_order(subject, body):
        return [Assertion(order)]
    if contrast := re.fullmatch(r"([^,]+),? nhung (?:cung )?(.+)", body):
        orders = [_simple_order(subject, part) for part in contrast.groups()]
        if all(orders):
            return [Assertion(order) for order in orders]
    if re.fullmatch(r"(?:thi )?(?:nguoc lai|the opposite)", body) and previous and previous[0] != subject:
        if len(previous[1]) == 1 and previous[1][0].affirmed and previous[1][0].order in {"fifo", "lifo"}:
            return [Assertion("lifo" if previous[1][0].order == "fifo" else "fifo")]
    if re.fullmatch(r"(?:thi )?(?:cung (?:the|nhu vay)|likewise|the same)", body) and previous and previous[0] != subject:
        if len(previous[1]) == 1 and previous[1][0].affirmed:
            return previous[1]
    if rejected := re.fullmatch(r"(.+) la sai", body):
        if order := _simple_order(subject, rejected[1]):
            return [Assertion(order, False)]
    if negative := re.fullmatch(r"(?:does not use|does not follow|is not) (fifo|lifo)", body):
        return [Assertion(negative[1], False)]
    if negative := re.fullmatch(r"(?:thi )?khong (.+?)(?: ma (.+))?", body):
        denied = _simple_order(subject, negative[1])
        affirmed = _simple_order(subject, negative[2]) if negative[2] else None
        if denied and (not negative[2] or affirmed):
            return [Assertion(denied, False)] + ([Assertion(affirmed)] if affirmed else [])
    if joined := re.fullmatch(r"(.+?) va (?:cung )?((?:dung|theo) .+)", body):
        orders = [_simple_order(subject, part) for part in joined.groups()]
        if all(orders):
            return [Assertion(order) for order in orders]
    if pair := PAIR.fullmatch(body):
        insert, first, last, remove, returned = pair.groups()
        operations = {"queue": ("enqueue", "dequeue"), "stack": ("push", "pop")}[subject]
        if insert in {operations[0], "them", "dua", "bo"} and remove in {operations[1], "lay", "lay ra"}:
            if order := _output_order([first, last], f"lay {returned} truoc"):
                return [Assertion(order)]
    if inputs and (order := _output_order(inputs, body)):
        return [Assertion(order)]
    if OPERATIONS.fullmatch(body) or NO_KNOWLEDGE.fullmatch(re.sub(r"^thi ", "", body)):
        return []
    return None


def _no_assertion(text: str, is_question: bool) -> bool:
    if is_question:
        question = re.fullmatch(r"co phai (.+) khong(?: a)?", text)
        head = HEAD.fullmatch(question[1]) if question else None
        return bool(head and _simple_order(SUBJECTS[head[1]], head[2]))
    if STUDY_CONTEXT.fullmatch(text):
        return True
    if conditional := re.fullmatch(r"neu (.+?) thi (.+)", text):
        head = HEAD.fullmatch(conditional[1])
        return bool(head and _simple_order(SUBJECTS[head[1]], head[2])
                    and not MENTION.search(conditional[2]) and not SCOPE_REFERENCE.search(conditional[2])
                    and not re.search(r"\b(?:nhung|tuy nhien|but)\b", conditional[2]))
    return bool(re.fullmatch(
        rf"(?:(?:em|toi|minh) )?(?:khong|chua) (?:biet|nho) (?:(?:{ALIAS}) co (?:dung|theo) (?:fifo|lifo) hay khong|"
        r"(?:cau nay|cai nao dung cho cai nao|cau truc nao dung nguyen ly nao))|"
        r"(?:fifo va lifo|lifo va fifo) (?:la hai tu (?:em|toi|minh) nho, )?(?:nhung )?"
        r"(?:em|toi|minh) (?:khong|chua) (?:biet|nho) cau truc nao dung nguyen ly nao",
        text,
    ))


def _scan(answer: str) -> tuple[dict[str, list[tuple[Assertion, str]]], set[str], list[str]]:
    evidence = {subject: [] for subject in ("queue", "stack")}
    unknown = set()
    ranges = []
    cursor = 0
    pending_example = None
    blanket_rejection = False
    clauses = split_clauses(answer)
    for clause_index, clause in enumerate(clauses):
        start = answer.index(clause, cursor)
        cursor = start + len(clause)
        is_question = answer[cursor:].lstrip().startswith("?")
        text = re.sub(r"\s+", " ", plain_text(clause)).strip()
        text = re.sub(r"^(?:o[ ,]+)?(?:(?:em|toi|minh) (?:nghi|hieu) la,\s*)|^(?:o|um),\s*", "", text)
        text = re.sub(r"^(?:con|while) ", "", text)
        text = re.sub(rf"^(?:em|toi|minh) (?:chi )?nho (?:la )?(?=(?:{ALIAS})\b)", "", text)
        if start == 0 and BLANKET_REJECTION.match(text):
            blanket_rejection = True
            text = BLANKET_REJECTION.sub("", text, count=1)
        inputs = pending_example[1] if pending_example else None
        quote = answer[pending_example[0]:cursor] if pending_example else clause
        if pending_example:
            text = re.sub(r"^khi lay het tung cai ra thi ", "", text)
        pending_example = None
        # A following explicit contrast can identify the subject of a leading analogy.
        if clause_index == 0 and len(clauses) > 1 and not is_question and ANALOGY.fullmatch(text):
            contrast = re.match(rf"con ({ALIAS})\b", plain_text(clauses[1]))
            if contrast:
                other = "stack" if SUBJECTS[contrast[1]] == "queue" else "queue"
                text = other + " " + text
                next_start = answer.index(clauses[1], cursor)
                quote = answer[start:next_start + len(clauses[1])]
        target = abstention_target(text) if not is_question else None
        if not is_question and (scoped := re.fullmatch(
                rf"(?:su khac nhau voi|ve) ({ALIAS}) (?:thi )?(?:em|toi|minh) (?:khong|chua) (?:biet|nho)", text)):
            target = scoped[1]
        if not inputs and (target == "" or target in SUBJECTS):
            continue
        if _no_assertion(text, is_question):
            if inputs:
                unknown.update(evidence)
            if STUDY_CONTEXT.fullmatch(text):
                ranges.append(quote)
            continue
        if not inputs and not is_question and not blanket_rejection:
            if both := re.fullmatch(r"both (queue|stack) and (queue|stack) (?:are|use|follow) (fifo|lifo)", text):
                if both[1] != both[2]:
                    for subject in both.groups()[:2]:
                        evidence[subject].append((Assertion(both[3]), quote))
                    ranges.append(quote)
                    continue
            orders = [re.fullmatch(ENGLISH_ORDER, part) for part in re.split(r",?\s+(?:whereas|while)\s+", text)]
            if all(orders):
                for order in orders:
                    kind = "fifo" if order[1] in {"oldest", "first inserted"} else "lifo"
                    evidence[order[2]].append((Assertion(kind), quote))
                ranges.append(quote)
                continue
        if not is_question and (example := SHARED_INPUT.fullmatch(text)):
            if inputs:
                unknown.update(evidence)
            pending_example = (start, re.findall(r"\b[a-z0-9]\b", example[1]))
            continue
        if not inputs and not is_question and (example := QUEUE_EXAMPLE.fullmatch(text)):
            order = _output_order(re.findall(r"\b[a-z0-9]\b", example[1]), f"lay {example[2]} truoc")
            if order:
                evidence["queue"].append((Assertion(order), quote))
                ranges.append(quote)
                continue
        if not inputs and not is_question and (rejected_previous := REJECT_PREVIOUS.fullmatch(text)):
            subject = SUBJECTS[rejected_previous[1]]
            earlier = evidence[subject]
            orders = {fact.order for fact, _ in earlier}
            if not blanket_rejection and subject not in unknown and len(orders) == 1 and all(fact.affirmed for fact, _ in earlier):
                denial = Assertion(next(iter(orders)), False)
                evidence[subject] = [(denial, old_quote) for _, old_quote in earlier] + [(denial, quote)]
                ranges.append(quote)
                continue
        rejected = re.fullmatch(r"co ban noi [\"“](.+)[\"”] nhung phat bieu do sai", text)
        if rejected and not is_question:
            head = HEAD.fullmatch(rejected[1])
            if head and (order := _simple_order(SUBJECTS[head[1]], head[2])):
                evidence[SUBJECTS[head[1]]].append((Assertion(order, False), quote))
                ranges.append(quote)
                continue
        correction_subject = None
        if retraction := RETRACT_SUBJECT.match(text):
            correction_subject = SUBJECTS[retraction[1]]
            text = text[retraction.end():]
        replacement = correction_body(text)
        corrected = replacement is not None or bool(CORRECTION.match(text)) or correction_subject is not None
        text = replacement if replacement is not None else CORRECTION.sub("", text, count=1)
        if corrected:
            blanket_rejection = False
        rejected_parts = set()
        if rejection := TRAILING_REJECTION.search(text):
            text = text[:rejection.start()]
            rejected_parts = {"y dau": {0}, "y thu hai": {1}}.get(rejection["scope"], {0, 1})
        parts = BOUNDARY.split(text)
        if rejected_parts:
            heads = [HEAD.fullmatch(part) for part in parts]
            if len(heads) != 2 or not all(heads) or SUBJECTS[heads[0][1]] == SUBJECTS[heads[1][1]]:
                unknown.update(evidence)
                continue
        previous = None
        replaced_subjects = set()
        for index, part in enumerate(parts):
            head = HEAD.fullmatch(part)
            subject = SUBJECTS[head[1]] if head else None
            if subject and not is_question and (correction_subject is None or correction_subject == subject):
                body = re.sub(r"^thi,\s*(?:um,\s*)?", "", head[2])
                facts = _assertions(subject, body, previous, inputs)
                if facts is not None and (facts or not corrected):
                    if corrected and subject not in replaced_subjects:
                        evidence[subject].clear()
                        replaced_subjects.add(subject)
                    previous = (subject, facts)
                    if blanket_rejection or index in rejected_parts:
                        if len(facts) != 1 or not facts[0].affirmed:
                            unknown.add(subject)
                            continue
                        facts = [Assertion(facts[0].order, False)]
                    attributed = quote
                    if (len(parts) > 1 and quote == clause and not inputs and not corrected
                            and not blanket_rejection and not rejected_parts
                            and not re.search(r"\b(?:nguoc lai|cung the|nhu vay|the opposite|likewise|the same)\b", body)):
                        offset = plain_text(clause).find(part)
                        excerpt = clause[offset:offset + len(part)]
                        if offset >= 0 and plain_text(excerpt) == part:
                            attributed = excerpt
                    evidence[subject].extend((fact, attributed) for fact in facts)
                    continue
            mentions = {SUBJECTS[match[0]] for match in MENTION.finditer(part)}
            # Free text can retract an earlier assertion. Preserve a sibling only
            # when the open clause explicitly names a single subject.
            if subject and mentions == {subject} and not SCOPE_REFERENCE.search(part) and not corrected:
                unknown.add(subject)
            else:
                unknown.update(evidence)
            previous = None
        ranges.append(quote)
    if pending_example:
        unknown.update(evidence)
    return evidence, unknown, ranges


def access_order_spans(answer: str) -> list[str]:
    _, unknown, ranges = _scan(answer)
    return [] if unknown else ranges


def check_access_order(answer: str, subject: str, expected: str, rule: str, *, language: str) -> FactCheck:
    evidence, unknown, _ = _scan(answer)
    if subject in unknown or not answer.strip():
        return FactCheck("unknown", 0, verification_rule=rule + ":unparsed_scope")
    claims = evidence[subject]
    quotes = tuple(dict.fromkeys(quote for _, quote in claims))
    affirmed = {fact.order for fact, _ in claims if fact.affirmed}
    denied = {fact.order for fact, _ in claims if not fact.affirmed}
    if len(affirmed) > 1 or affirmed & denied:
        reason = "The answer makes conflicting claims about this point." if language == "en" else "Có phát biểu mâu thuẫn về cùng tiêu chí."
        return FactCheck("conflicted", .99, reason, claims[0][1], verification_rule=rule,
                         evidence_quotes=quotes, conflict_confirmed=True)
    if not affirmed and expected not in denied:
        reason = "The answer does not state this order." if language == "en" else "Câu trả lời chưa nêu thứ tự này."
        return FactCheck("missing", .99, reason, verification_rule=rule + ":closed_absence")
    correct = expected in affirmed
    order = next(iter(affirmed), expected)
    quote = next(quote for fact, quote in claims if fact.order == order and fact.affirmed == bool(affirmed))
    reason = "Checked the stated insertion and removal order." if language == "en" else "Đã đối chiếu thứ tự thêm và lấy phần tử."
    return FactCheck("supported" if correct else "contradicted", .99, reason, quote,
                     verification_rule=rule, evidence_quotes=quotes)
