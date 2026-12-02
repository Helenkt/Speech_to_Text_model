"""Source-bound practice criteria and closed checks for two DSA101 questions."""
from __future__ import annotations

import re

from app.services.course_verifier import CourseFact, parse_course_fact
from app.services.fact_guard import FactCheck, plain_text, split_clauses
from app.services.queue_stack_facts import check_access_order
from app.services.rubric_contract import digest


VERSION = "dsa-structured-v1"
ACCESS_VERSION = "dsa-queue-stack-v2"
COMPONENT_VERSION = "dsa-components-v2"
STRUCTURED_VERSIONS = {VERSION, ACCESS_VERSION, COMPONENT_VERSION}
COMPONENT_WEIGHTS = {"scan": 1, "start": 3, "increment": 3, "mark": 2, "total": 1}
ACCESS_MEANINGS = {
    "vi": {
        "queue": "Hàng đợi (Queue) lấy ra trước phần tử được đưa vào sớm nhất (FIFO).",
        "stack": "Ngăn xếp (Stack) lấy ra trước phần tử được đưa vào muộn nhất (LIFO).",
    },
    "en": {
        "queue": "A queue removes the earliest inserted item first (FIFO).",
        "stack": "A stack removes the most recently inserted item first (LIFO).",
    },
}
QUEUE = ("Queue hoạt động theo FIFO", "access_order", "queue", "fifo")
STACK = ("Stack hoạt động theo LIFO", "access_order", "stack", "lifo")
SCAN = ("Duyệt qua mọi đỉnh của đồ thị", "scan", "all_vertices", "yes")
START = ("Bắt đầu BFS hoặc DFS từ đỉnh chưa thăm", "start", "traversal", "unvisited")
COUNT = ("Tăng biến đếm một lần khi gặp đỉnh chưa thăm để bắt đầu lượt duyệt", "increment", "counter", "unvisited")
MARK = ("Đánh dấu mọi đỉnh thuộc cùng thành phần liên thông trong lượt duyệt", "mark", "component", "all")
TOTAL = ("Giá trị cuối của biến đếm là số thành phần liên thông", "total", "counter", "components")


def _english(criterion, claim):
    return (claim, *criterion[1:])


# Each group earns only the budget of its original key point.
# Bind to the question, reference answer and all key points to reject edited sources.
RUBRICS = {
    ("vi", "Q_DSA_009"): ("c771c97b1a45c807342627974691b0ea4c9570595daacfaa83bba91730bee14e",
                           ((QUEUE,), (STACK,))),
    ("en", "Q_DSA_009"): ("579485a1a56966d5eccd31817c43295e4ef94ade2abc99294e83775d5d3e667e",
                           ((_english(QUEUE, "A queue uses FIFO"),), (_english(STACK, "A stack uses LIFO"),))),
    ("vi", "Q_DSA_089"): ("e30d7d09e88b7be1842851214934a1e50c1c45e9a90ec9366717e94ffcfbc620",
                           ((SCAN, START, COUNT, MARK), (TOTAL,))),
    ("en", "Q_DSA_089"): ("a850cf85064f8454aa07c4bf1d917f471f6a75db4ff106eeb7928059983094c4",
                           ((_english(SCAN, "Iterate through all vertices"),
                             _english(START, "Start BFS or DFS from each unvisited vertex"),
                             _english(COUNT, "Increment the counter once for each new traversal from an unvisited vertex")),
                            (_english(MARK, "Mark every vertex in the current connected component as visited"),
                             _english(TOTAL, "The final counter is the number of connected components")))),
}


def source_groups(question):
    subject = " ".join(plain_text(str(question.get("subject") or "")).split())
    if subject not in {"dsa101", "cau truc du lieu va giai thuat", "data structures and algorithms"}:
        return None
    entry = RUBRICS.get((question.get("language"), question.get("id")))
    if entry and digest([question.get(key) for key in ("question", "reference_answer", "key_points")]) == entry[0]:
        return entry[1]
    return None


def structured_version(question):
    return ((question.get("rubric_snapshot") or {}).get("contract") or {}).get("schema_version")


def access_order_meanings(question):
    if structured_version(question) != ACCESS_VERSION:
        return {}
    points = set(question.get("key_points") or [])
    return {item["claim"]: item["semantic_claim"]
            for item in question["rubric_snapshot"]["contract"]["criteria"] if item["claim"] in points}


_BFS_DFS = r"(?:bfs(?:\s*(?:/|hoac|or)\s*dfs)?|dfs)"
_COMPONENT_PATTERNS = (
    (r"(?:duyet qua|duyet|xet) (?:tat ca (?:cac )?|moi )dinh(?: cua do thi)?|(?:iterate through|visit|scan) all vertices", SCAN),
    (rf"(?:bat dau|chay) {_BFS_DFS} tu (?:moi |mot )?dinh chua (?:duoc )?tham|(?:start|run) {_BFS_DFS} from (?:each |an )?unvisited vertex", START),
    (rf"(?:bat dau|chay) {_BFS_DFS} tu (?:moi |mot )?dinh da (?:duoc )?tham|(?:start|run) {_BFS_DFS} from (?:each |a )?visited vertex",
     ("", "start", "traversal", "visited")),
    (r"tang (?:bien )?dem(?: len 1| mot lan)? (?:moi khi|khi) gap dinh chua (?:duoc )?tham|"
     r"(?:moi khi|khi) gap dinh chua (?:duoc )?tham,? (?:thi )?tang (?:bien )?dem(?: len 1| mot lan)?|"
     r"increment the counter(?: once)? (?:for each new traversal from|when encountering) (?:an )?unvisited vertex", COUNT),
    (r"tang (?:bien )?dem(?: len 1| mot lan)? (?:moi lan tham mot dinh|khi gap dinh da tham)|"
     r"increment the counter (?:for every vertex|when encountering a visited vertex)", ("", "increment", "counter", "wrong_trigger")),
    (rf"(?:{_BFS_DFS} )?danh dau (?:tat ca (?:cac )?|moi |toan bo (?:cac )?)dinh (?:thuoc )?cung thanh phan lien thong(?: la da tham)?|"
     r"(?:each traversal )?marks? (?:every vertex|all vertices) in (?:the current|that) (?:connected )?component as visited", MARK),
    (r"(?:gia tri cuoi(?: cung)? cua bien dem|bien dem cuoi cung) (?:chinh )?la so (?:luong )?thanh phan lien thong|"
     r"the final counter(?: value)? (?:is|equals) the (?:total )?number of connected components", TOTAL),
    (r"(?:gia tri cuoi(?: cung)? cua bien dem|bien dem cuoi cung) la so (?:luong )?dinh(?: da tham)?|"
     r"the final counter(?: value)? (?:is|equals) the number of vertices", ("", "total", "counter", "vertices")),
)

_COMPONENT_EXTENSIONS = (
    (r"(?:di(?: qua)?|xet) het (?:(?:tat ca )?(?:cac )?dinh|danh sach dinh)(?: cua do thi)?"
     r"|walk over every vertex(?: in the graph)?",
     "scan", "all_vertices", "yes"),
    (r"tang (?:bien )?dem (?:o|tai) moi dinh (?:duoc )?tham", "increment", "counter", "wrong_trigger"),
    (rf"{_BFS_DFS} di toi dau thi ghi nhan da tham o do(?: de lan sau khoi tinh lai)?|"
     r"record every (?:node|vertex) reached by that search(?: so none is counted twice)?",
     "mark", "component", "all"),
    (r"so dem cuoi(?: cung)? la so (?:nhom|thanh phan) lien thong|"
     r"once the loop is done the count is the number of (?:connected )?components",
     "total", "counter", "components"),
    (rf"(?:moi lan|khi) bat dau (?:mot )?(?:luot )?{_BFS_DFS} moi (?:thi )?tang (?:bien )?dem (?:mot lan|len 1)",
     "increment", "counter", "unvisited"),
    (r"tang (?:bien )?dem len (?:[2-9]\d*|hai|ba) khi gap dinh chua (?:duoc )?tham",
     "increment", "counter", "wrong_amount"),
    (rf"tang (?:bien )?dem moi lan ham {_BFS_DFS} duoc goi,?\s*ke ca loi goi de quy",
     "increment", "counter", "wrong_trigger"),
    (rf"(?:trong luot {_BFS_DFS} dau )?danh dau moi dinh cua do thi (?:la )?da tham(?: ke ca cac dinh khong toi duoc)?",
     "mark", "component", "all_graph"),
    (r"(?:gia tri cuoi(?: cung)? cua bien dem|bien dem cuoi cung) la so (?:luong )?canh",
     "total", "counter", "edges"),
)
_COMPONENT_CHAIN = re.compile(
    rf"duyet qua moi dinh,\s*(?:moi khi )?gap dinh chua (?:duoc )?tham thi "
    rf"tang (?:bien )?dem (?:len 1|mot lan) roi chay {_BFS_DFS} tu dinh do,\s*"
    r"danh dau (?:moi|tat ca cac) dinh (?:thuoc )?cung thanh phan lien thong"
)
_COMPONENT_CORRECTION = re.compile(r"^(?:(?:em|toi|minh) )?(?:dinh chinh|sua lai|correction):\s*")
_COMPONENT_DISCOVERY = re.compile(
    rf"gap dinh nao chua (?:duoc )?(?:tham|ghe) thi (?:cong mot vao|tang mot vao) (?:bien )?dem "
    rf"roi tu (?:chinh )?dinh do chay {_BFS_DFS}|"
    rf"if a vertex is (?:still )?(?:unvisited|unseen), (?:that is a new group, so )?"
    rf"add one to the count and (?:launch|start|run) {_BFS_DFS} from it"
)
_COMPONENT_STEP = re.compile(
    rf"(?:cu )?gap dinh(?: nao)? chua (?:duoc )?(?:tham|ghe) thi "
    rf"(?:(?:cong mot|tang (?:bien )?dem (?:len 1|mot lan)) va )?"
    rf"(?:chay|bat dau) {_BFS_DFS} tu dinh do\s*(?:,\s*|va\s+)"
    r"(?:ghi dau|danh dau) (?:tat ca )?(?:cac |nhung )?dinh (?:ma )?(?:co the )?(?:di )?toi duoc"
)
_COMPONENT_TALLY = re.compile(
    r"(?:khi khong con dinh nao chua (?:tham|ghe),\s*)?(?:con so da cong|bien dem cuoi cung|so dem cuoi cung)"
    r" la so (?:luong )?thanh phan lien thong"
)
_COMPONENT_BOUNDARY = re.compile(
    r"\s+(?=(?:Bắt đầu|Chạy|Tăng biến đếm|Đánh dấu|Biến đếm cuối cùng|Giá trị cuối cùng của biến đếm)\b)",
    re.I,
)


def _fact(clause, *, components=False):
    if fact := parse_course_fact(clause):
        return fact if fact.kind == "access_order" else None
    value = re.sub(r"^(?:em|toi|minh)\s+(?:se\s+)?", "", plain_text(clause).strip(" ."))
    for pattern, (_, kind, subject, expected) in _COMPONENT_PATTERNS:
        if re.fullmatch(pattern, value):
            return CourseFact(kind, subject, expected)
    if components:
        for pattern, kind, subject, expected in _COMPONENT_EXTENSIONS:
            if re.fullmatch(pattern, value):
                return CourseFact(kind, subject, expected)
    return None


def parsed_clauses(answer, *, components=False):
    """Every clause must be a complete assertion in the supported grammar."""
    if re.search(r"""[?'"‘’“”]""", answer):
        return []
    result = []
    for clause in split_clauses(answer):
        normalized = re.sub(r"^(?:em|toi|minh)\s+(?:se\s+)?", "", plain_text(clause))
        if components and _COMPONENT_STEP.fullmatch(normalized):
            criteria = (START, COUNT, MARK) if re.search(r"\b(?:cong mot|tang (?:bien )?dem)\b", normalized) else (START, MARK)
            result.append((clause, [CourseFact(*criterion[1:]) for criterion in criteria]))
            continue
        if components and _COMPONENT_TALLY.fullmatch(normalized):
            result.append((clause, [CourseFact(*TOTAL[1:])]))
            continue
        if components and re.fullmatch(
            r"tang (?:bien )?dem (?:o|tai) moi dinh (?:duoc )?tham va dung so do lam so thanh phan lien thong",
            normalized,
        ):
            result.append((clause, [CourseFact("increment", "counter", "wrong_trigger"),
                                    CourseFact("total", "counter", "vertices")]))
            continue
        if components and _COMPONENT_CHAIN.fullmatch(normalized):
            result.append((clause, [CourseFact(*criterion[1:]) for criterion in (SCAN, START, COUNT, MARK)]))
            continue
        if components and _COMPONENT_DISCOVERY.fullmatch(normalized):
            result.append((clause, [CourseFact(*criterion[1:]) for criterion in (START, COUNT)]))
            continue
        if components and (correction := _COMPONENT_CORRECTION.match(normalized)):
            fact = _fact(normalized[correction.end():], components=True)
            if not fact or fact.kind == "access_order":
                return []
            result = [(quote, [existing for existing in facts
                               if (existing.kind, existing.subject) != (fact.kind, fact.subject)])
                      for quote, facts in result]
            result.append((clause, [fact]))
            continue
        fact = _fact(clause, components=components)
        if fact:
            result.append((clause, [fact]))
            continue
        if components:
            statements = _COMPONENT_BOUNDARY.split(clause)
            component_facts = [_fact(statement, components=True) for statement in statements]
            if len(statements) > 1 and all(fact and fact.kind != "access_order" for fact in component_facts):
                result.append((clause, component_facts))
                continue
        parts = re.split(r",\s*(?:còn\s+)?|\s+(?:còn|và|and|while)\s+", clause, flags=re.I)
        facts = [_fact(part.strip()) for part in parts]
        if len(facts) < 2 or any(f is None or f.kind != "access_order" for f in facts):
            return []
        result.append((clause, facts))
    return result


def check_order_criterion(question, answer, point):
    """Interpret the saved claim. The original comparison requires both orders."""
    version = structured_version(question)
    language = question.get("language", "vi")
    if version == ACCESS_VERSION:
        criteria = question["rubric_snapshot"]["contract"]["criteria"]
        target = next((c.get("verification") for c in criteria if c["claim"] == point), None)
        if target and target["kind"] == "access_order":
            return check_access_order(answer, target["subject"], target["value"], ACCESS_VERSION + ":access_order", language=language)
        return None
    if question.get("rubric_snapshot") or question.get("id") != "Q_DSA_009" or language != "vi":
        return None
    claim = plain_text(point).strip(" .")
    first = "queue hoat dong theo nguyen ly fifo: phan tu them vao dau tien duoc lay ra dau tien"
    comparison = "khac voi stack (lifo), queue giu dung thu tu cac phan tu theo thu tu chung duoc them vao"
    if claim not in {first, comparison}:
        return None
    rule = "source-access-order"
    queue = check_access_order(answer, "queue", "fifo", rule, language=language)
    if claim == first:
        return queue
    stack = check_access_order(answer, "stack", "lifo", rule, language=language)
    for fact in (queue, stack):
        if fact.grading_status == "contradicted":
            return fact
    if None in (queue.grading_status, stack.grading_status):
        return FactCheck("unknown", 0, verification_rule=rule + ":unparsed_scope")
    if "missing" in (queue.grading_status, stack.grading_status):
        return FactCheck("missing", .99, "Chưa giải thích đủ thứ tự của cả Queue và Stack.",
                         verification_rule=rule + ":closed_absence")
    quotes = tuple(dict.fromkeys(queue.evidence_quotes + stack.evidence_quotes))
    return FactCheck("supported", .99, "Đã đối chiếu cả hai thứ tự.", quotes[0],
                     verification_rule=rule, evidence_quotes=quotes)


def check_structured_point(question, answer, point):
    order = check_order_criterion(question, answer, point)
    if order is not None:
        return order
    snapshot = question.get("rubric_snapshot") or {}
    contract = snapshot.get("contract") or {}
    version = contract.get("schema_version")
    if version not in STRUCTURED_VERSIONS:
        return FactCheck("unknown", 0)
    criterion = next((item for item in contract["criteria"] if item["claim"] == point), {})
    expected = criterion.get("verification")
    if not expected:
        return FactCheck("unknown", 0)
    rule = f"{version}:{expected['kind']}"
    parsed = parsed_clauses(answer, components=version == COMPONENT_VERSION)
    if not parsed:
        # Send unfamiliar clauses to semantic review, with no keyword credit.
        return FactCheck("unknown", 0, verification_rule=rule + ":unparsed_scope")
    values = [(quote, f.value == expected["value"]) for quote, facts in parsed for f in facts
              if (f.kind, f.subject) == (expected["kind"], expected["subject"])]
    if len({value for _, value in values}) > 1:
        return FactCheck("conflicted", .99, "Có phát biểu mâu thuẫn về cùng tiêu chí.",
                         values[0][0], verification_rule=rule,
                         evidence_quotes=tuple(dict.fromkeys(quote for quote, _ in values)),
                         conflict_confirmed=True)
    if not values:
        return FactCheck("missing", .99, "Câu trả lời chưa nêu yêu cầu này.",
                         verification_rule=rule + ":closed_absence")
    quote, correct = values[0]
    return FactCheck("supported" if correct else "contradicted", .99,
                     "Đối chiếu quan hệ hoặc điều kiện được khai báo trong rubric.",
                     quote, verification_rule=rule,
                     evidence_quotes=tuple(dict.fromkeys(text for text, _ in values)))
