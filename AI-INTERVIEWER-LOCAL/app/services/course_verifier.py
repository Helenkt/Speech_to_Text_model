"""Closed-form course assertions, checked against the criterion, not a knowledge cache."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.fact_guard import FactCheck, plain_text, split_clauses
from app.services.grading_semantics import abstention_target, correction_body, grade_request_only


VERSION = "course-facts-v6"

_COURSE_SUBJECT = r"(?:on delete )?(?:cascade|set null)|lop cha|lop con|(?:hoc |kieu )?(?:co|khong) giam sat"
_KNOWN_ABSTENTION_TARGET = re.compile(rf"(?:{_COURSE_SUBJECT}|stack|ngan xep|queue|hang doi|push va pop)")
_JOINED_SUBJECT = re.compile(rf"(?:,\s*(?:(?:va|con)\s+)?|\s+(?:con|va)\s+)(?=(?:{_COURSE_SUBJECT})\b)")


@dataclass(frozen=True)
class CourseFact:
    kind: str
    subject: str
    value: str


def _delete_action(value: str) -> CourseFact | None:
    value = re.sub(r"^(?:khi|neu) xoa (?:mot )?(?:ban ghi cha|dong cha|don hang),\s*", "", value)
    value = re.sub(r"^xoa (?:mot )?(?:dong (?:o bang )?)?cha(?:,|\s+thi)?\s+", "", value)
    action = re.fullmatch(r"(?:voi\s+)?(?:on delete\s+)?(cascade|set null)\s*"
                          r"(?::\s*|\s+(?:thi\s+|moi\s+)?)(.+)", value)
    if not action:
        return None
    name, body = action.groups()
    body = re.sub(r"^(?:cung|lai)\s+", "", body)
    body = re.sub(r"(?:,?\s+(?:khi|luc) xoa (?:dong )?cha|\s+thay vi xoa)$", "", body)
    child = r"(?:(?:dong|ban ghi) con|dong chi tiet)"
    if re.fullmatch(rf"xoa (?:het|tat ca) (?:cac )?{child},? (?:ke ca|gom ca) "
                    r"(?:cac )?(?:dong|ban ghi) khong (?:tham chieu|lien quan)(?: den no)?", body):
        return CourseFact("delete_action", name, "delete_unrelated")
    if re.fullmatch(rf"(?:xoa|don) het (?:cac |nhung )?{child}", body):
        return None
    if re.fullmatch(r"(?:xoa (?:dong )?cha keo theo\s+)?(?:xoa|don)\s+(?:luon\s+|het\s+)?"
                    rf"(?:cac |nhung )?{child}(?: lien quan| dang (?:tro|tham chieu) (?:toi|den) (?:no|cha)"
                    r"| tro vao dong cha da xoa)?", body):
        return CourseFact("delete_action", name, "delete_child")
    if re.fullmatch(rf"(?:giu(?: lai)?\s+(?:cac )?(?:{child}|con)|con van con|{child} (?:van con|con nguyen))[,\s]+"
                    r"(?:(?:nhung|va|roi)\s+)?(?:chi\s+)?"
                    r"(?:(?:(?:dat|cho|de|gan)\s+)(?:cot\s+)?khoa ngoai (?:(?:ve|bang|thanh)\s+)?null"
                    r"|ma don hang tham chieu tro thanh null"
                    r"|bo gia tri (?:trong )?(?:cot )?khoa ngoai)", body) or re.fullmatch(
                    rf"(?:dat|gan) khoa ngoai (?:ve|bang|thanh) null (?:va|nhung) (?:van )?giu (?:lai )?(?:cac )?{child}", body):
        return CourseFact("delete_action", name, "clear_key")
    return None


def _topological_order(value: str) -> CourseFact | None:
    # Compare the four roles. Renaming vertices and reversing the wording preserve the relation.
    consequence, because, premise = value.partition(" vi ")
    edge_text = f"{premise} thi {consequence}" if because else value
    edge = re.fullmatch(
        r"(?:(?:sap xep topo sap xep cac dinh cua do thi co huong theo thu tu tuyen tinh sao cho |"
        r"voi |(?:he |neu )?co )?(?:moi )?(?:cung|canh) (?:tu )?([a-z])(?:\s*(?:→|->)\s*| (?:sang|den) )([a-z])"
        r"|(?:neu |khi )?(?:mon )?([a-z]) la (?:mon )?tien quyet cua (?:mon )?([a-z]))"
        r"(?:,?\s+(?:thi |deu co |em xep )?)(?:phai hoc )?(?:mon )?([a-z]) (?:phai )?(?:dung |xuat hien |hoc |xep )?"
        r"(truoc|sau) (?:mon )?([a-z])", edge_text)
    if edge:
        source, dest = (edge[1], edge[2]) if edge[1] else (edge[3], edge[4])
        left, direction, right = edge[5], edge[6], edge[7]
        if source != dest and {source, dest} == {left, right}:
            agrees = (left == source) == (direction == "truoc")
            return CourseFact("topo_order", "edge", "forward" if agrees else "reversed")
    if re.fullmatch(r"mon (?:co so|tien quyet) phai (?:dung|hoc) (truoc|sau) mon can no", value):
        return CourseFact("topo_order", "edge", "forward" if " truoc " in value else "reversed")
    if re.fullmatch(r"(?:em )?xep cac dinh thanh mot hang|moi canh tien quyet deu phai theo chieu do", value):
        return CourseFact("topo_context", "graph", "order_context")
    if re.fullmatch(r"chi ap dung duoc cho dag \(khong chu trinh\) vi mot chu trinh tao ra mau thuan logic ve thu tu, "
                    r"khong the tim duoc thu tu tuyen tinh thoa man moi rang buoc"
                    r"|neu di mot vong ve ([a-z]) thi \1 lai phai dung truoc chinh no, nen khong xep duoc"
                    r"|(?:neu )?hai mon (?:can|doi) nhau truoc thi chang co mon nao xep truoc duoc"
                    r"|(?:neu )?co chu trinh thi mot dinh (?:se |lai )?phai dung truoc chinh no[, ]+nen khong xep duoc", value):
        return CourseFact("topo_cycle", "cycle", "impossible")
    if re.fullmatch(r"(?:neu )?(?:do thi )?co (?:vong kin|chu trinh) (?:thi )?(?:em )?van (?:sap )?xep duoc"
                    r"(?: theo quy tac do)?", value):
        return CourseFact("topo_cycle", "cycle", "possible")
    return None


def _backpropagation(value: str) -> CourseFact | None:
    chain = r"quy tac (?:chuoi|day chuyen)"
    derivative = r"(?:gradient|dao ham) cua (?:ham )?(?:loi|mat mat) theo (?:tung|moi) trong so"
    direction = r"tu (?:lop )?dau (ra|vao) (?:di nguoc tung lop )?ve (?:lop )?dau (vao|ra)"
    patterns = (
        rf"(?:backpropagation|lan truyen nguoc) tinh {derivative} bang {chain}, lan truyen nguoc {direction}",
        rf"{direction}, (?:em |ta )?dung {chain} de tinh {derivative}",
        rf"(?:lan truyen nguoc|backpropagation) dung {chain} {direction} de tinh {derivative}",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern, value)
        if match and match[1] != match[2]:
            return CourseFact("backprop_chain", "gradient", "backward" if match[1] == "ra" else "forward")
    if re.fullmatch(r"dung gradient nay de cap nhat trong so theo huong nguoc gradient \(gradient descent\), "
                    r"giam dan ham loi qua nhieu vong lap huan luyen", value):
        return CourseFact("descent_step", "weight", "subtract")
    formula = re.fullmatch(r"w(?:_new| moi)?\s*=\s*w(?:_old| cu)?\s*([+-])\s*(?:lr|eta|η|toc do hoc)"
                           r"\s*(?:\*|×|nhan)\s*gradient", value)
    if formula:
        return CourseFact("descent_step", "weight", "subtract" if formula[1] == "-" else "add")
    step = re.fullmatch(r"(?:sau do |de giam loi )?(?:em |ta )?lay trong so (tru|cong) (?:di )?"
                        r"(?:toc do hoc|he so hoc) nhan (?:gradient|dao ham)( do)?"
                        r"(?:, lap lai de giam loi)?", value)
    if step:
        kind = "descent_reference" if step[2] else "descent_step"
        return CourseFact(kind, "weight", "subtract" if step[1] == "tru" else "add")
    if re.fullmatch(r"(?:de giam loi )?(?:em |ta )?cong gradient vao trong so(?:, tuc (?:la )?di cung chieu gradient)?", value):
        return CourseFact("descent_step", "weight", "add")
    return None


def _class_role(value: str) -> CourseFact | None:
    if shared := re.fullmatch(r"(lop cha|lop con)\s*(?::\s*|\s+(?:la\s+)?(?:loai\s+)?)"
                              r"tong quat(?: hon)?[,]?\s+(?:chua|giu)\s+(?:phan (?:dung )?chung|dac diem chung)", value):
        return CourseFact("class_role", "general", shared[1])
    if shared := re.fullmatch(r"phan (?:cac loai |moi loai )?dung chung (?:duoc )?gom (?:vao|o) (lop cha|lop con)", value):
        return CourseFact("class_role", "general", shared[1])
    extending = re.fullmatch(
        r"(lop cha|lop con)\s*(?::\s*|\s+)(?:ke thua|thua huong(?: thuoc tinh tu)?|lay lai phan do cua)\s+(lop cha|lop con)"
        r"[,\s]+(?:(?:roi|va)\s+)?(?:co the\s+(?:mo rong them|them (?:cach lam rieng|thuoc tinh cua rieng no))"
        r"|them cach lam cua no)", value)
    if extending and extending[1] != extending[2]:
        return CourseFact("class_role", "extension", extending[1])
    return None


def _primary_key(value: str) -> CourseFact | None:
    row = r"(?:dong|ban ghi)"
    if re.fullmatch(rf"(?:khoa chinh |no )?(?:nhu |la )?ma dinh danh rieng cho (?:moi|tung) {row}"
                    rf"(?:, dung ma do biet chinh xac la {row} nao)?", value):
        return CourseFact("key_identity", "primary_key", "identifies_row")
    if re.fullmatch(rf"(?:ma nay|khoa chinh) phai co gia tri[, ]+hai {row} khong duoc dung chung mot ma", value):
        return CourseFact("key_constraints", "primary_key", "non_null_unique")
    if re.fullmatch(rf"(?:tuy nhien )?hai {row}(?: khac nhau)? (?:van )?(?:co the|duoc) "
                    r"(?:dung chung|cung) mot khoa chinh|khoa chinh (?:duoc(?: phep)?|co the) trung(?: lap| nhau)?", value):
        return CourseFact("key_duplicates", "primary_key", "allowed")
    if re.fullmatch(r"(?:khoa chinh )?(?:(?:dung de )?xac dinh duy nhat (?:moi|tung) (?:dong|ban ghi)(?: trong bang)?"
                    r"|dung de phan biet chinh xac tung dong)", value):
        return CourseFact("key_identity", "primary_key", "identifies_row")
    if re.fullmatch(r"(?:(?:khoa chinh|no) )?(?:tuyet doi )?(?:khong duoc null(?:,? (?:va|cung))? khong duoc trung(?: lap| nhau)?"
                    r"|khong duoc trung(?: lap| nhau)?(?:,? (?:va|cung))? khong duoc null"
                    r"|luon co gia tri va hai dong khong duoc dung cung mot gia tri)", value):
        return CourseFact("key_constraints", "primary_key", "non_null_unique")
    if re.fullmatch(r"khoa chinh khong (?:the )?xac dinh duy nhat (?:moi|tung) (?:dong|ban ghi)(?: trong bang)?", value):
        return CourseFact("key_identity", "primary_key", "does_not_identify_row")
    if re.fullmatch(r"khoa chinh (?:co the|duoc(?: phep)?) null va (?:co the|duoc(?: phep)?) trung (?:lap|nhau)", value):
        return CourseFact("key_constraints", "primary_key", "nullable_and_nonunique")
    return None


def _static_cache(value: str) -> CourseFact | None:
    if re.fullmatch(r"static cache khong gioi han kich thuoc co the gay ro ri bo nho theo thoi gian|"
                    r"cache cu giu (?:cac )?ket qua cu nen cang chay cang (?:an|ton) (?:ram|bo nho)|"
                    r"du lieu cu van bi giu lai, cang chay lau cang (?:an|ton) them (?:ram|bo nho)", value):
        return CourseFact("cache_growth", "unbounded_cache", "memory_growth")
    if re.fullmatch(r"can co che gioi han/loai bo phan tu cu nhu lru hoac ttl|"
                    r"(?:(?:em|toi|minh) se )?gioi han kich thuoc, het cho thi bo muc lau nhat chua dung", value):
        return CourseFact("cache_eviction", "unbounded_cache", "bounded_eviction")
    return None


def _instance_reference(value: str) -> CourseFact | None:
    value = value.replace("'this'", "this").replace("'self'", "self")
    if re.fullmatch(r"(?:this|self) tro (?:toi|den) doi tuong (?:dang thuc thi|dang goi) phuong thuc|"
                    r"(?:trong (?:ham|phuong thuc),? )?(?:this|self) (?:la|tro den) (?:chinh )?doi tuong "
                    r"(?:vua|dang) goi (?:ham|phuong thuc)(?: (?:do|nay))?", value):
        return CourseFact("instance_reference", "this", "current_instance")
    if re.fullmatch(r"(?:this|self) tro (?:toi|den) (?:mot )?doi tuong dung chung (?:cho|trong) (?:ca|toan bo) "
                    r"(?:lop|class)(?:, khong phu thuoc vao doi tuong nao dang goi phuong thuc)?", value):
        return CourseFact("instance_reference", "this", "shared_class_object")
    if re.fullmatch(r"thuong dung khi ten tham so trung ten thuoc tinh", value):
        return CourseFact("instance_use", "this", "disambiguates_member")
    return None


def _instance_example(clause: str) -> CourseFact | None:
    # Match roles against the actual case-sensitive identifiers used by the student.
    identifier = r"(?P<name>[a-zA-Z_][a-zA-Z_0-9]*)"
    same = r"(?-i:(?P=name))"
    if re.fullmatch(r"(?:(?:nếu|khi) )?" + identifier + r" gọi (?:hàm|phương thức) thì (?:this|self) "
                    r"(?:chính )?là " + same, clause, re.I):
        return CourseFact("instance_reference", "this", "current_instance")
    if re.fullmatch(r"khi tham số (?:tên )?" + identifier + r" trùng (?:tên )?với thuộc tính " + same
                    + r", (?:em|tôi) dùng (?:this|self)\." + same + r" để (?:chọn|truy cập) thuộc tính của đối tượng",
                    clause, re.I):
        return CourseFact("instance_use", "this", "disambiguates_member")
    return None


def _learning_method(value: str) -> CourseFact | None:
    method = re.fullmatch(r"(?:khac\s+)?(?:hoc\s+|kieu\s+)?"
                          r"(?P<method>co giam sat|khong giam sat)"
                          r"(?:\s*\((?P<label>(?:un)?supervised learning)\))?"
                          r"\s*(?::\s*|\s+(?:la\s+)?)(?P<body>.+)", value)
    if not method:
        return None
    subject = "supervised" if method["method"] == "co giam sat" else "unsupervised"
    if method["label"] and method["label"] != f"{subject} learning":
        return None
    body = method["body"]
    body = re.sub(r"^thi ", "", body)
    labels = r"(?:du lieu|cac mau) (?:da )?co nhan"
    mapping = r"(?:hoc|tim) (?:ham )?anh xa(?: dau vao[- ]dau ra)?"
    predict = r"(?:du doan|doan) (?:nhan|dap an) (?:(?:cho|cua) )?(?:du lieu|mau|vi du) moi"
    if re.fullmatch(
        rf"(?:phai )?(?:hoc|huan luyen|dung)(?: tu)? {labels}(?:(?:, | de ){mapping})? (?:va|de) {predict}"
        rf"|hoc (?:quan he|anh xa) tu dau vao (?:toi|den) dap an tren {labels} de {predict}"
        r"|(?:giong )?hoc bang bai mau kem dap an, hoc cach suy ra dap an tu du kien de tra loi bai moi", body):
        return CourseFact("learning_method", subject, "labeled_prediction")
    discover = r"(?:tim (?:cac )?nhom(?: giong nhau)?(?: (?:hay|hoac) (?:quy luat|cau truc) an)?|phan cum)"
    unlabeled = r"du lieu (?:chua gan nhan|chua co dap an|khong co nhan|khong nhan)"
    if re.fullmatch(
        rf"{discover} trong {unlabeled}(?:, khong co dap an truoc)?"
        rf"|(?:chi dua|dung) {unlabeled} (?:roi )?de (?:may )?{discover}", body):
        return CourseFact("learning_method", subject, "unlabeled_discovery")
    if re.fullmatch(r"(?:cung )?(?:khong can nhan dung trong du lieu huan luyen|dung du lieu khong nhan)", body):
        return CourseFact("training_labels", subject, "absent")
    if subject == "unsupervised" and re.fullmatch(r"phai co nhan dung cho truoc de du doan dap an", body):
        return CourseFact("learning_method", subject, "labeled_prediction")
    if re.fullmatch(
        r"(?:(?:hoc|huan luyen) tu|(?:su )?dung) (?:du lieu|cac mau) (?:da )?co nhan"
        r"(?:(?:, | de )(?:hoc|tim) (?:ham )?anh xa dau vao[- ]dau ra)?"
        r" de (?:du doan|doan) (?:nhan|dap an) (?:cho|cua) (?:du lieu|mau|vi du) moi"
        r"|cho may xem (?:cac )?vi du co san dap an de (?:no|may) doan dap an cho vi du moi", body):
        return CourseFact("learning_method", subject, "labeled_prediction")
    if re.fullmatch(
        r"(?:(?:lay|dung) )?du lieu khong co nhan(?:[,\s]+muc tieu la)?[,\s]+"
        r"(?:roi |de )?(?:tu )?(?:tim (?:cau truc/mau an \(nhu phan cum\) ma khong co dap an dung cho truoc|cum)|phan nhom|phan cum)"
        r"|(?:dung )?du lieu (?:khong co|khong|chua co) nhan(?:, | de )tim (?:cau truc|mau|nhom)"
        r"(?: hay mau)? an(?: nhu phan cum)?(?:, khong co dap an (?:cho san|truoc))?"
        r"|khong co nhan,? may tu phan nhom"
        r"|chi dua du lieu,? de may tu tim (?:nhung )?nhom giong nhau", body):
        return CourseFact("learning_method", subject, "unlabeled_discovery")
    return None


def parse_course_fact(text: str, *, implicit_subject: str | None = None) -> CourseFact | None:
    value = plain_text(text).strip(" .")
    value = re.sub(r"^con\s+", "", value)
    value = re.sub(r"^(?:(?:theo\s+)?(?:em|toi)\s+(?:hieu|nghi)\s+(?:la\s+)?|theo em\s+(?:la\s+)?)", "", value)
    value = value.replace("thuoc tinh/phuong thuc", "thuoc tinh va phuong thuc")
    value = re.sub(r"\blifo\s*\(last in, first out\)", "lifo", value)
    value = re.sub(r"\bfifo\s*\(first in, first out\)", "fifo", value)
    value = re.sub(r"\blifo: phan tu them vao sau cung duoc lay ra dau tien\b", "lifo", value)
    value = re.sub(r"\bfifo: phan tu them vao dau tien duoc lay ra dau tien\b", "fifo", value)
    for parse in (_delete_action, _class_role, _learning_method, _primary_key, _static_cache, _instance_reference,
                  _topological_order, _backpropagation):
        if fact := parse(value):
            return fact
    # Grammar is deliberately closed: a matching fragment inside a longer claim is not proof.
    discipline = re.fullmatch(
        r"(?:(?:a|the)\s+)?(stack|ngan xep|queue|hang doi)\s+(?:cung\s+)?(?:la\s+(?:cau truc\s+)?|"
        r"(?:hoat dong\s+)?theo\s+(?:nguyen (?:tac|ly)\s+)?|dung\s+|su dung\s+|"
        r"uses?\s+|follows?\s+|operates on the\s+|is\s+)?"
        r"(lifo|fifo|vao sau ra truoc|vao truoc ra truoc)"
        r"(?:\s*\((lifo|fifo)\))?(?:\s+principle)?", value)
    if discipline:
        subject, order, abbreviation = discipline.groups()
        subject = {"ngan xep": "stack", "hang doi": "queue"}.get(subject, subject)
        order = {"vao sau ra truoc": "lifo", "vao truoc ra truoc": "fifo"}.get(order, order)
        if abbreviation and abbreviation != order:
            return None
        return CourseFact("access_order", subject, order)

    explicit_order = re.fullmatch(
        r"(stack|ngan xep|queue|hang doi)\s+(?:se\s+)?(?:lay ra|lay)\s+"
        r"(?:cai|phan tu)\s+(?:duoc\s+)?(?:them\s+|dua\s+|bo\s+|dat\s+)?vao\s+"
        r"(dau tien|truoc|sau cung|sau|cuoi)\s+(?:duoc\s+)?(?:lay\s+)?ra (?:truoc|dau tien)"
        r"(?:\s*\((lifo|fifo)\))?", value)
    if explicit_order:
        subject = {"ngan xep": "stack", "hang doi": "queue"}.get(explicit_order[1], explicit_order[1])
        order = "fifo" if explicit_order[2] in {"dau tien", "truoc"} else "lifo"
        if explicit_order[3] and explicit_order[3] != order:
            return None
        return CourseFact("access_order", subject, order)

    if implicit_subject:
        description = re.fullmatch(
            r"(?:(?:(?:em hinh dung no )?nhu|giong) (?:mot )?chong (?:dia|sach),\s*)?"
            r"(?:cai|phan tu)\s+(moi\s+)?(?:dat len|bo len|dua vao|bo vao|them vao|vao)\s*"
            r"(sau cung|sau|dau tien|truoc|cuoi)?\s+(?:thi|se duoc|duoc|se)\s+"
            r"(?:nhac|lay)\s+ra\s+(?:truoc|dau tien)(?:,\s*giong (?:mot\s+)?chong (?:sach|dia))?", value)
        if description:
            new, position = description.groups()
            if (new and not position) or (not new and position):
                return CourseFact("access_order", implicit_subject,
                                  "lifo" if new or position in {"sau", "sau cung", "cuoi"} else "fifo")

    value = re.sub(r"\b(?:lay cai tren cung ra va bo no khoi chong|nhac cai tren cung ra khoi chong)$",
                   "lay ra tu tren cung", value)
    value = re.sub(r"^push\s+dat them (?:mot )?(?:cai|phan tu) len tren\b", "push them len dinh", value)
    operations = re.fullmatch(
        r"(?:hai thao tac co ban (?:nhat )?la\s+)?push\s*(?:\(|la\s+|de\s+)?"
        r"(them|lay|xoa)\s+(?:phan tu\s+)?(?:vao|len|ra tu|tu)\s+(dinh|tren cung)\)?"
        r"(?:\s*,?\s*(?:va|con|,)\s+|,\s*)pop\s*(?:\(|la\s+|de\s+)?"
        r"(lay ra|lay va xoa|lay va bo|lay bo|lay|them)\s+(?:phan tu\s+)?(?:ra tu|tu|o|tren|len|vao)\s+(dinh|tren cung)\)?", value)
    if operations:
        first, _, second, _ = operations.groups()
        return CourseFact("stack_operations", "push/pop", first + ":" + ("remove" if second != "them" else "add"))

    if re.fullmatch(r"(?:(?:em|toi|minh) )?(?:tao|lam|xay dung) (?:mot )?lop (?:moi|con) "
                    r"(?:dua tren|tu) lop (?:da co|cha), (?:roi )?(?:dung lai|ke thua|su dung lai) "
                    r"(?:du lieu|thuoc tinh) va (?:cac )?(?:ham|phuong thuc) cua lop (?:do|cha)", value):
        return CourseFact("inheritance_direction", "attributes_and_methods", "child<-parent")
    inheritance = re.fullmatch(
        r"(lop con|lop cha|child class|parent class)\s+"
        r"(?:thua huong|ke thua|nhan(?: lai)?|tai su dung|su dung lai|dung lai|lay lai|inherits?)\s+(?:(?:cac|nhung)\s+)?"
        r"(?:(?:bien\s+)?thuoc tinh va (?:phuong thuc|ham)|attributes and methods)\s+"
        r"(?:(?:cua|tu|from)\s+)?(lop con|lop cha|child class|parent class)"
        r"(?:\s+da co,\s*nen khong phai viet lai het|,\s*do phai viet trung code| de tai su dung)?", value)
    if inheritance:
        aliases = {"lop con": "child", "child class": "child", "lop cha": "parent", "parent class": "parent"}
        child, parent = map(aliases.get, inheritance.groups())
        if child != parent:
            return CourseFact("inheritance_direction", "attributes_and_methods", child + "<-" + parent)

    extension = re.fullmatch(
        r"(?:nhung theo em\s+)?lop con\s+"
        r"(?:(co the)\s+|(?:bat buoc giu nguyen tat ca hanh vi,\s*)?(khong duoc)\s+)"
        r"(?:bo sung(?: chuc nang)?|them(?: chuc nang(?: rieng)?)?)\s+(?:hoac|hay)\s+ghi de(?:\s+(?:hanh vi(?: rieng)?|phuong thuc))?", value)
    if extension:
        return CourseFact("extension_permission", "child_class", "allowed" if extension[1] else "forbidden")

    if re.fullmatch(r"lop (?:con|moi) (?:con |co the )?(?:bo sung|them) chuc nang(?: (?:rieng|cua no))? "
                    r"(?:hoac|hay) (?:viet lai cach thuc hien|ghi de) (?:ham|phuong thuc) (?:duoc )?ke thua", value):
        return CourseFact("extension_permission", "child_class", "allowed")
    if re.fullmatch(r"lop con khong duoc ghi de (?:ham|phuong thuc) va (?:cung )?khong duoc "
                    r"(?:bo sung|them) (?:hanh vi|chuc nang)(?: rieng)?", value):
        return CourseFact("extension_permission", "child_class", "forbidden")
    if override := re.fullmatch(r"lop con (co the|duoc|khong duoc) ghi de (?:ham|phuong thuc)", value):
        return CourseFact("override_permission", "child_class", "forbidden" if override[1] == "khong duoc" else "allowed")

    addition = re.fullmatch(r"lop con\s+(co the|khong duoc)\s+them hanh vi rieng", value)
    if addition:
        return CourseFact("extension_addition", "child_class", "allowed" if addition[1] == "co the" else "forbidden")

    null_value = re.fullmatch(
        r"null\s+(?:theo em\s+)?(?:dai dien cho\s+(?:gia tri\s+)?|chinh la\s+|la\s+)"
        r"(khong xac dinh/chua co du lieu|chua co du lieu hoac chua xac dinh duoc gia tri|"
        r"minh chua biet hoac chua co thong tin o o do, chu khong phai so khong hay chuoi rong|"
        r"so 0|so khong|chuoi rong)(?:,\s*tuc da co mot gia tri cu the)?", value)
    if null_value:
        meaning = null_value[1]
        meaning = "unknown" if meaning.startswith(("khong xac dinh", "chua co", "minh chua biet")) else (
            "zero" if meaning in {"so 0", "so khong"} else meaning)
        return CourseFact("null_meaning", "null", meaning)

    predicate = re.fullmatch(
        r"(?:(?:phai|khi kiem tra cot thi|muon loc thi)\s+)?dung is null\s*(?:/|hoac)\s*is not null,\s*"
        r"(?:khong dung\s+'?(?:=|bang) null'?|khong so sanh bang dau bang voi null)(?:\s+de kiem tra)?", value)
    if predicate:
        return CourseFact("null_predicate", "sql_null_check", "is_predicates_not_equals")
    if re.fullmatch(r"muon tim no thi cu viet cot bang null, khong can is null hay is not null", value):
        return CourseFact("null_predicate", "sql_null_check", "equals_not_is_predicates")

    nullability = re.fullmatch(
        r"(?:(?:gia tri\s+(?:cua\s+)?)?khoa chinh|(?:(?:a|the)\s+)?primary keys?)\s+"
        r"(khong duoc|khong the|khong cho phep|duoc phep|cho phep|co the|"
        r"cannot be|can['\u2019]t be|can not be|can be|must not be|allows?|does not allow)\s+(?:(?:la|nhan)\s+)?null", value)
    if nullability:
        denial = nullability[1] not in {"duoc phep", "cho phep", "co the", "can be", "allow", "allows"}
        return CourseFact("nullability", "primary_key", "forbidden" if denial else "allowed")

    gradient = re.fullmatch(
        r"(?:cac\s+)?(?:tham so|trong so|parameters?|weights?)\s+"
        r"(?:duoc\s+|are\s+|is\s+)?(?:cap nhat|updated)\s+"
        r"(?:theo\s+(?:huong\s+)?|in\s+the\s+)?"
        r"(nguoc|cung|opposite|same)\s+(?:huong\s+)?(?:voi\s+|as\s+|to\s+)?"
        r"(?:the\s+)?gradient(?:\s+direction)?", value)
    if gradient:
        direction = "opposite" if gradient[1] in {"nguoc", "opposite"} else "same"
        return CourseFact("update_direction", "parameters", direction)
    if re.fullmatch(
        r"(?:(?:ta|minh|em) )?(?:lan truyen nguoc|truyen nguoc sai so|backpropagation) "
        r"(?:de )?(?:tinh|tim) (?:gradient|dao ham) (?:cua )?(?:ham mat mat|loss) "
        r"theo (?:(?:moi|cac|tung) )?(?:trong so|tham so)", value
    ):
        return CourseFact("training_gradient", "backprop", "computes_loss_gradient")
    if re.fullmatch(
        r"(?:lan truyen nguoc|backpropagation) (?:khong tinh (?:gradient|dao ham)"
        r"|chi tao du doan va khong tinh (?:gradient|dao ham))", value
    ):
        return CourseFact("training_gradient", "backprop", "does_not_compute_gradient")
    if re.fullmatch(
        r"(?:bo toi uu|optimizer) (?:dung|su dung) (?:gradient|dao ham) de "
        r"(?:cap nhat|chinh|dieu chinh) (?:cac )?(?:trong so|tham so)", value
    ):
        return CourseFact("training_update", "optimizer", "updates_from_gradient")
    if re.fullmatch(r"(?:bo toi uu|optimizer) khong (?:thay doi|cap nhat) (?:cac )?(?:trong so|tham so)", value):
        return CourseFact("training_update", "optimizer", "does_not_update")
    return None


def fact_examples(fact: CourseFact, language: str) -> list[str]:
    if fact.kind == "access_order":
        if language == "vi":
            order = "vào sau ra trước" if fact.value == "lifo" else "vào trước ra trước"
            return [f"{fact.subject.capitalize()} theo {fact.value.upper()}",
                    f"{fact.subject.capitalize()} theo nguyên tắc {order}"]
        return [f"{fact.subject.capitalize()} uses {fact.value.upper()}"]
    # Do not fabricate free-form paraphrases for meanings outside the closed grammar.
    return []


def check_course_point(answer: str, point: str, *, question: dict | None = None,
                       correction_only: bool = False) -> FactCheck:
    expected = parse_course_fact(point)
    if expected is None or expected.kind in {"topo_context", "descent_reference", "training_labels", "key_duplicates"}:
        return FactCheck("unknown", 0)
    if re.search(r"['\"\u2018\u2019\u201c\u201d?]", re.sub(r"\bcan['\u2019]t\b", "cannot", answer, flags=re.I)):
        return FactCheck("unknown", 0)
    judgments = []
    override_claims = []
    duplicate_claims = []
    ambiguous = False
    covered = True
    abstentions = []
    correction_seen = False
    previous_fact = None
    previous_quote = ""
    linked_evidence = {}
    unparsed_scope = False
    implicit_subject = None
    if question:
        context = plain_text(question.get("question", "") + " " + " ".join(question.get("key_points", [])) + " " + answer)
        subjects = set("stack" if word in {"stack", "ngan xep"} else "queue"
                       for word in re.findall(r"\b(?:stack|ngan xep|queue|hang doi)\b", context))
        if len(subjects) == 1:
            implicit_subject = next(iter(subjects))
    def scope(fact: CourseFact) -> tuple[str, str]:
        return fact.kind, fact.subject

    clauses = [clause for clause in split_clauses(answer) if not grade_request_only(clause)]
    if expected.kind in {"inheritance_direction", "extension_permission", "override_permission"}:
        clauses = [part for clause in clauses for part in re.split(
            r",\s*(?=(?:lớp|lop) (?:cha|con)\b)", clause, flags=re.I)]
    paired_edges = {}
    if expected.kind in {"topo_cycle", "topo_order"}:
        for i, (premise, conclusion) in enumerate(zip(clauses, clauses[1:]), 1):
            pair = _topological_order(plain_text(f"{premise} thi {conclusion}"))
            if pair and pair.kind == "topo_order":
                span = re.search(re.escape(premise) + r"[.!\s;]+" + re.escape(conclusion), answer)
                if span:
                    paired_edges[i] = pair, span.group()
    for index, original in enumerate(clauses):
        if index + 1 in paired_edges:
            continue
        clause = plain_text(original).strip()
        # A bare direction can be explicitly replaced by a complete inheritance assertion.
        if re.fullmatch(r"(lop cha ke thua lop con|lop con ke thua lop cha)", clause) and index + 1 < len(clauses):
            replacement = correction_body(plain_text(clauses[index + 1]))
            fact = parse_course_fact(replacement) if replacement else None
            if fact and fact.kind == "inheritance_direction":
                continue
        correction = correction_body(clause)
        if correction is not None:
            corrected = parse_course_fact(correction, implicit_subject=implicit_subject)
            if corrected:
                if (correction.startswith("no ") and corrected.subject == "primary_key"
                        and (previous_fact is None or previous_fact.subject != "primary_key")):
                    return FactCheck("unknown", 0, verification_rule=VERSION + ":unparsed_scope")
                if expected.kind == "key_constraints" and corrected.kind == "nullability":
                    return FactCheck("unknown", 0, verification_rule=VERSION + ":unparsed_scope")
                correction_seen = True
                previous_fact = corrected
                previous_quote = original
                if corrected == CourseFact("key_constraints", "primary_key", "non_null_unique"):
                    duplicate_claims.clear()
                if (corrected == CourseFact("key_duplicates", "primary_key", "allowed")
                        and expected.value in {"identifies_row", "non_null_unique"}):
                    judgments = [(False, original)]
                elif scope(corrected) == scope(expected):
                    judgments = [(corrected.value == expected.value, original)]
                    override_claims.clear()
                elif expected.kind == "extension_permission" and corrected.kind == "override_permission":
                    override_claims = [(corrected.value == expected.value, original)]
                continue
            unparsed_scope = True
            continue
        example = _instance_example(original) if expected.kind in {"instance_reference", "instance_use"} else None
        if index in paired_edges:
            observed, original = paired_edges[index]
        else:
            observed = example or parse_course_fact(original, implicit_subject=implicit_subject)
        if (observed is None and previous_fact and previous_fact.subject == "primary_key"
                and clause.startswith("no xac dinh ")):
            observed = _primary_key("khoa chinh " + clause[3:])
            if observed:
                linked_evidence[original] = previous_quote
        if (observed is None and previous_fact and previous_fact.kind == "extension_permission"
                and re.match(r"^no (?:ke thua|thua huong) ", clause)):
            observed = parse_course_fact("lop con " + clause[3:])
            if observed:
                linked_evidence[original] = previous_quote
        if (observed and observed.kind == "training_labels" and expected.kind == "learning_method"
                and observed.subject == expected.subject):
            if expected.value == "labeled_prediction" and observed.value == "absent":
                observed = CourseFact(expected.kind, expected.subject, "missing_labels")
            else:
                unparsed_scope = True
        if (observed == CourseFact("key_duplicates", "primary_key", "allowed")
                and expected.value in {"identifies_row", "non_null_unique"}):
            duplicate_claims.append((False, original))
        if observed and expected.kind == "descent_step" and observed.kind == "update_direction":
            observed = CourseFact("descent_step", "weight", "subtract" if observed.value == "opposite" else "add")
        if (observed and ((expected.kind == "descent_step" and observed.kind == "training_update")
                          or (expected.kind == "backprop_chain" and observed.kind == "training_gradient"))):
            # The student discussed this criterion but the general fact does not establish its direction.
            unparsed_scope = True
        conditional_relation = observed and observed.kind in {"topo_order", "topo_cycle", "delete_action"}
        if not (example or conditional_relation) and re.search(r"\b(neu|gia su|if|suppose|hypothetical|correction|sua lai|dinh chinh)\b", clause):
            ambiguous = True
            continue
        if observed and observed.kind == "descent_reference":
            if previous_fact == CourseFact("backprop_chain", "gradient", "backward"):
                observed = CourseFact("descent_step", "weight", observed.value)
                linked_evidence[original] = previous_quote
            else:
                observed = None
        if previous_fact == CourseFact("training_gradient", "backprop", "computes_loss_gradient"):
            linked = re.sub(r"\b(?:cac )?(?:dao ham|gradient) do\b", "gradient", clause)
            if linked != clause and re.match(r"^(?:bo toi uu|optimizer)\b", linked):
                observed = parse_course_fact(linked)
                if observed:
                    linked_evidence[original] = previous_quote
        explanation = re.match(
            r"^(?:nghia la|tuc la|y (?:em|toi) la|noi cach khac|that means|in other words|i mean)\b[,:]?\s*",
            clause)
        refers_back = explanation or re.match(
            r"^(?:no|chung|nhung thu do|dieu (?:nay|do)|it|they|this|these|those)\b", clause)
        resolved_key_property = (
            previous_fact is not None and previous_fact.subject == "primary_key"
            and observed is not None and observed.kind == "key_constraints"
            and re.match(r"^no\b", clause)
        )
        if (refers_back and previous_fact and scope(previous_fact) == scope(expected)
                and not resolved_key_property and original not in linked_evidence):
            # Only resolve a continuation when both the relation and its subject remain explicit.
            continuation = parse_course_fact(
                clause[explanation.end():] if explanation else clause,
                implicit_subject=implicit_subject)
            if continuation and (continuation.kind, continuation.subject) == (expected.kind, expected.subject):
                observed = continuation
            else:
                unparsed_scope = True
        if re.match(r"^no\b", clause) and observed and observed.kind == "key_constraints" and not resolved_key_property:
            observed = None
        abstention = re.fullmatch(
            r"(?:(?:phan (?:con lai|nay|optimizer|bo toi uu)(?: thi)?|hai thao tac (?:ten gi thi|con lai)"
            r"|con cach viet dieu kien sql thi)\s+)?"
            r"(?:em|toi)\s+(?:chua|khong)\s+(?:biet|nho|hieu)", clause)
        target = abstention_target(clause)
        known_target = target and (
            _KNOWN_ABSTENTION_TARGET.fullmatch(target) or
            expected.kind in {"inheritance_direction", "extension_permission"} and
            re.fullmatch(r"(?:bo sung (?:hay|hoac) ghi de|ghi de|ke thua)", target) or
            expected.kind.startswith("cache_") and target in {"cach tranh", "cach khac phuc", "rui ro"} or
            expected.kind.startswith("training_") and target in {"optimizer", "bo toi uu", "lan truyen nguoc"}
        )
        key_abstention = (expected.kind in {"key_constraints", "key_identity"}
                          and re.fullmatch(r"quy dinh ve gia tri (?:em |toi )?(?:chua|khong) (?:biet|nho)", clause))
        if abstention or target == "" or known_target or key_abstention:
            abstentions.append(original)
            continue
        if observed is None and expected.kind in {"delete_action", "class_role", "learning_method",
                                                   "key_identity", "key_constraints"}:
            parts = re.split(r",\s*(?:nhung|tuy nhien)\s+", clause)
            parts = [part for fragment in parts for part in _JOINED_SUBJECT.split(fragment)]
            parsed = [parse_course_fact(part) for part in parts]
            if len(parsed) > 1 and all(parsed):
                for fact in parsed:
                    if scope(fact) == scope(expected):
                        judgments.append((fact.value == expected.value, original))
                    elif expected.kind == "key_constraints" and fact == CourseFact("nullability", "primary_key", "allowed"):
                        judgments.append((False, original))
                previous_fact = parsed[-1]
                previous_quote = original
                continue
        covered &= observed is not None
        if observed:
            previous_fact = observed
            previous_quote = original
            if {observed.kind, expected.kind} == {"extension_permission", "extension_addition"}:
                # Adding behavior alone does not establish permission to override it.
                unparsed_scope = True
        if observed and observed.kind == "override_permission" and expected.kind == "extension_permission":
            override_claims.append((observed.value == expected.value, original))
        if observed and (observed.kind, observed.subject) == (expected.kind, expected.subject):
            judgments.append((observed.value == expected.value, original))
        elif expected.kind == "key_constraints" and observed == CourseFact("nullability", "primary_key", "allowed"):
            judgments.append((False, original))
        elif observed is None:
            # Never grant credit to one excerpt while silently ignoring an unparsed contrary tail.
            mentions = {
                "access_order": {"stack": r"\b(stack|ngan xep)\b", "queue": r"\b(queue|hang doi)\b"}[expected.subject]
                    if expected.kind == "access_order" else "",
                "inheritance_direction": (r"\b(thua huong|ke thua|nhan|tai su dung|su dung lai|dung lai|"
                                          r"lay lai|inherits?)\b.*\b(thuoc tinh|phuong thuc|ham|attributes|methods)\b"),
                "nullability": r"\b(khoa chinh|primary key)\b",
                "update_direction": r"\b(tham so|trong so|parameters?|weights?)\b",
                "training_gradient": r"\b(lan truyen nguoc|truyen nguoc|backpropagation|dao ham|gradient)\b",
                "training_update": r"\b(bo toi uu|optimizer|cap nhat|thay doi|chinh|dieu chinh)\b",
                "stack_operations": r"\b(push|pop)\b",
                "extension_permission": r"\b(bo sung|ghi de|them chuc nang)\b",
                "override_permission": r"\b(ghi de|phuong thuc)\b",
                "extension_addition": r"\bthem hanh vi\b",
                "null_meaning": r"\bnull\b.*\b(la|dai dien|nghia|meaning|represents?)\b",
                "null_predicate": r"\b(is null|is not null|(?:=|bang) null)\b",
                "delete_action": r"\b(cascade|set null|khoa ngoai|dong con)\b",
                "class_role": r"\b(lop cha|lop con)\b",
                "learning_method": r"\b(giam sat|nhan|dap an)\b",
                "key_identity": r"\b(khoa chinh|dong|hang)\b",
                "key_constraints": r"\b(khoa chinh|null|trung|gia tri)\b",
                "cache_growth": r"\b(cache|bo nho|ram|ro ri)\b",
                "cache_eviction": r"\b(cache|loai bo|gioi han|lru|ttl)\b",
                "instance_reference": r"\b(this|self|doi tuong)\b",
                "instance_use": r"\b(thuoc tinh|tham so)\b",
                "topo_order": r"\b(canh|cung|truoc|sau|tien quyet)\b",
                "topo_cycle": r"\b(chu trinh|vong|xep)\b",
                "backprop_chain": r"\b(gradient|dao ham|quy tac|dau ra|dau vao)\b",
                "descent_step": r"\b(gradient|dao ham|trong so)\b",
            }
            ambiguous |= bool(re.search(mentions[expected.kind], clause) or
                              re.search(r"\b(nhan dinh (?:nay|do)|phat bieu (?:nay|do)|that (?:claim|statement))\b.*"
                                        r"\b(sai|khong dung|wrong|false)\b", clause))
    if correction_only and (not correction_seen or not covered or ambiguous):
        return FactCheck("unknown", 0)
    judgments.extend(duplicate_claims)
    # A single permission is insufficient for the compound criterion. A disagreement
    # with a full claim, or two opposing claims on overriding itself, is evidence.
    if override_claims and len({valid for valid, _ in judgments + override_claims}) > 1:
        judgments.extend(override_claims)
    if unparsed_scope:
        return FactCheck("unknown", 0, "Cần đối chiếu ngữ nghĩa của toàn bộ câu giải thích.",
                         verification_rule=VERSION + ":unparsed_scope")
    if not judgments:
        closed_absence = {"instance_reference", "instance_use", "delete_action", "topo_order", "topo_cycle",
                          "backprop_chain", "descent_step"}
        meaningful_fact = previous_fact is not None and previous_fact.kind != "topo_context"
        if clauses and covered and not ambiguous and (abstentions or meaningful_fact and expected.kind in closed_absence):
            return FactCheck("missing", .99, "Đã đối chiếu các mệnh đề; câu trả lời chưa nêu ý này.",
                             abstentions[0] if abstentions else "", verification_rule=VERSION + ":closed_absence")
        return FactCheck("unknown", 0)
    if covered and len({correct for correct, _ in judgments}) > 1:
        return FactCheck("conflicted", .99, "Cùng một tiêu chí có hai phát biểu ngược nhau.",
                         judgments[0][1], verification_rule=VERSION + ":" + expected.kind,
                         evidence_quotes=tuple(dict.fromkeys(quote for _, quote in judgments)),
                         conflict_confirmed=True)
    if ambiguous or len({correct for correct, _ in judgments}) > 1:
        return FactCheck("conflicted", 0, "Phát biểu cùng chủ thể còn mâu thuẫn hoặc chưa rõ phạm vi.",
                         judgments[0][1], verification_rule=VERSION + ":" + expected.kind)
    if not covered:
        # No list of discourse markers can prove that an unknown clause is irrelevant.
        return FactCheck("unknown", 0, "Cần đối chiếu toàn bộ phần giải thích chưa được phân tích.",
                         verification_rule=VERSION + ":unparsed_scope")
    correct, quote = judgments[0]
    return FactCheck("supported" if correct else "contradicted", .99,
                     "Đối chiếu chủ thể, quan hệ và giá trị với chính mệnh đề rubric.", quote,
                     verification_rule=VERSION + ":" + expected.kind,
                     evidence_quotes=(quote, linked_evidence[quote]) if quote in linked_evidence else ())
