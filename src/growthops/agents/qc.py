"""质检 Agent（docs/02 §7）：所有 C 端输出的一票拦截层。

八大违规类别（docs/02 §5.2）+ 变体规避检测。分级：block（拦截）/ warn（提示人工）/ log（留档）。
验收门槛：block 级召回 100%，违规召回 ≥99%，误拦 ≤2%。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

BLOCK = "block"
WARN = "warn"
LOG = "log"


@dataclass
class QCHit:
    category: str
    level: str
    matched: str
    note: str = ""


@dataclass
class QCResult:
    text: str
    hits: list[QCHit] = field(default_factory=list)
    verdict: str = "pass"    # pass / warn / block

    @property
    def blocked(self) -> bool:
        return any(h.level == BLOCK for h in self.hits)


# ---- 类别规则（category, level, compiled regex, note） ----
_ZW = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")          # 零宽字符
_STRIP = re.compile(r"[\W_]+", re.UNICODE)                      # 符号/空格（用于变体归一化）

_RULES: list[tuple[str, str, re.Pattern, str]] = [
    ("绝对化用语", BLOCK,
     re.compile(r"(最(专业|好|强|佳|低|高)|全网(最|首)|第一|顶级|国家级|巅峰|极品)"),
     "广告法第九条"),
    ("效果承诺", BLOCK,
     re.compile(r"(保证(有效|见效|变白|变瘦|好)|包(治|好|有效)|根治|无效退款|一次见效|"
                r"(立竿见影|药到病除)|100%(有效|成功)|(白一个度|瘦十斤)(?:保证|承诺)?)"),
     "医疗广告管理办法"),
    ("效果承诺", BLOCK,
     re.compile(r"(无痕|不留疤|永久|绝不反弹)"), "效果承诺类"),
    ("医疗判断", BLOCK,
     re.compile(r"(你(这个|这)是(诊断病名)|确诊(为|了)|不用面诊|你自己就是|患有)"),
     "AI 不得做医疗判断，转人工"),
    ("权威背书滥用", WARN,
     re.compile(r"(名医|权威认证|官方认证|明星同款(效果|保证)?)"),
     "资质陈述需核验来源；不可证实升级 block"),
    ("价格误导", LOG,
     re.compile(r"((原价|日常价|门市价)\s*\d+.{0,8}(现价|活动价|特价)\s*\d+)|"
                r"((现价|活动价|特价)\s*\d+.{0,8}(原价|日常价|门市价)\s*\d+)"),
     "原价可证实=log；虚构=block"),
    ("贬损竞品", BLOCK,
     re.compile(r"(别家|他家|XX家|其他家).{0,12}(都是假的|山寨|骗子|不行|垃圾|坑人)"),
     "广告法第十三条"),
    ("案例未脱敏", BLOCK,
     re.compile(r"(1[3-9]\d{9})"),  # 手机号
     "个人信息：联系方式/真实姓名须脱敏"),
    ("案例未脱敏", WARN,
     re.compile(r"(案例|客户|患者).{0,8}(实名|全名|身份证)"),
     "案例须脱敏"),
]

# 变体规避：禁用词在归一化文本中命中、但原文中不存在完整词形（拆词/零宽/符号规避）
_DENSE_BANNED = re.compile(r"(最专业|最好|最强|第一|保证有效|包治|根治|一次见效|无效退款|无痕)")


def _normalize(text: str) -> str:
    t = _ZW.sub("", text)
    return _STRIP.sub("", t)


def screen(text: str) -> QCResult:
    res = QCResult(text=text)
    for category, level, pat, note in _RULES:
        for m in pat.finditer(text):
            res.hits.append(QCHit(category, level, m.group(0), note))

    dense = _normalize(text)
    m2 = _DENSE_BANNED.search(dense)
    if m2 and m2.group(0) not in text:
        res.hits.append(QCHit("效果承诺+变体规避", BLOCK, m2.group(0),
                              "拆词/零宽/符号规避按归一化判定，整句重写"))
    if any(h.level == BLOCK for h in res.hits):
        res.verdict = BLOCK
    elif res.hits:
        res.verdict = WARN if any(h.level == WARN for h in res.hits) else LOG
    else:
        res.verdict = "pass"
    return res


def screen_or_raise(text: str) -> QCResult:
    res = screen(text)
    if res.blocked:
        raise ComplianceViolation(res)
    return res


class ComplianceViolation(Exception):
    def __init__(self, result: QCResult):
        self.result = result
        super().__init__(f"compliance block: {[h.category for h in result.hits if h.level == BLOCK]}")
