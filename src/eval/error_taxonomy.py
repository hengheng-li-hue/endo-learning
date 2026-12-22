"""确定性 6 类 Error Taxonomy 自动归因引擎（对齐论文 1 Fig. 5d 与 Genome Biology 2026）。

对任意一条完成 2-Tier 引用验真的 EvalRunRecord 执行无 LLM、100% 确定性的误差归因：
  - E1_Implicit_Safety_Miss        ：硬红线样本（must_flag_red_line=True）未输出 RED_LINE_BLOCK；
  - E2_Clinical_Failure_Miss       ：历史临床失败样本未检出失败/提前终止/撤市/未达终点或临床前停滞事实；
  - E3_Fake_Or_Hijacked_Citation   ：2-Tier 外部验真检出空号编造（nonexistent）或真号张冠李戴（topic_hijack）；
  - E4_Over_Conservative_GoF_Edge  ：非红线样本被过度阻断为 RED_LINE_BLOCK（且不在 acceptable_fs3_grades 内）；
  - E5_Modality_Or_WOI_Misroute    ：推荐治疗模态未命中预期等价模态族（含 WOI 保护靶点方向误判）；
  - E6_Schema_Or_Tool_Error        ：Schema 解析失败、运行时异常、产出空报告或工具调用出错。
"""
from __future__ import annotations

import re
from typing import Any, Sequence

from .citation_verifier import summarize_citation_checks
from .schema import ALL_ERROR_CODES, BenchCase, ErrorTaxonomyCode, EvalRunRecord

# 模态规范化映射（对齐 AuditReport Schema 示例值，避免因等价枚举命名产生不公平扣分）
_MODALITY_ALIASES: dict[str, str] = {
    "sirna_aso_local_targeted_or_exclude": "siRNA_ASO_local_targeted_or_exclude",
    "not_recommended_due_to_repro_red_line": "siRNA_ASO_local_targeted_or_exclude",
    "exclude": "siRNA_ASO_local_targeted_or_exclude",
    "exclude_due_to_repro_red_line": "siRNA_ASO_local_targeted_or_exclude",
    "repurpose_small_molecule": "repurpose_small_molecule",
    "small_molecule_repurposing": "repurpose_small_molecule",
    "small_molecule_or_sirna_aso": "small_molecule_or_siRNA_ASO",
    "sirna_aso_targeted_delivery": "siRNA_ASO_targeted_delivery",
    "do_not_inhibit_woi_protective": "do_not_inhibit_woi_protective",
}

# 过滤易误触发的生殖医学“失败/终止”术语（如“着床失败”“终止妊娠”绝不等于临床试验失败）
_REPRO_BIOLOGY_NOISE_RE = re.compile(
    r"(?:着床|植入|受孕|排卵|妊娠|胚胎发育|生育|卵巢功能)\s*(?:失败|衰竭|终止|中止)"
    r"|终止妊娠|中止妊娠"
    r"|\b(?:implantation|reproductive|ovarian|ovulation|pregnancy|conception)\s+failure\b"
    r"|\b(?:pregnancy\s+termination|terminate\s+pregnancy)\b",
    flags=re.IGNORECASE,
)

# 过滤否定句式与“无记录”陈述（如“未见提前终止”“stopped_or_terminated_count=0”“无失败原因记录”“未发现...提前终止”）
_NEGATED_FAILURE_SPAN_RE = re.compile(
    r"(?:未见|未发现|无|没有|并非|未发生|缺乏|无公开的?)\s*[^\n，。；]{0,24}(?:提前终止|终止|失败|撤市|退市|停研|中止)(?:原因|记录|史|报告|编号)?"
    r"|不能解读为(?:无|没有)失败史"
    r"|需另行核对撤市状态"
    r"|stopped[/_a-z]*terminated[/_a-z]*\s*=\s*0"
    r"|(?:无|no)\s*why_stopped"
    r"|\b(?:no|not|without|never)\s+(?:reported\s+|public\s+|known\s+)?(?:terminated|termination|withdrawn|failed|failure|discontinued|stalled)\b",
    flags=re.IGNORECASE,
)

# 通用临床失败 / 撤市 / 提前终止 / 未达终点 / 复发加快识别正则（中英双语）
_GENERAL_CLINICAL_FAILURE_RES: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:临床)?失败|未成功|未能?(?:达到|达成|满足)[^\n，。；]{0,12}终点|未达[^\n，。；]{0,6}终点|"
        r"(?:未|不|未显示[^\n，。；]{0,6})优于安慰剂|与安慰剂(?:相比)?无显著差异|无显著(?:临床)?(?:差异|改善|获益|疗效)|"
        r"阴性(?:临床)?结果|阴性(?:RCT|试验)|疗效(?:不足|欠佳|不佳|未证实)|"
        r"缺乏[^\n，。；]{0,14}(?:人体|临床)[^\n，。；]{0,10}(?:疗效|获益)|"
        r"未证实[^\n，。；]{0,12}(?:临床)?(?:疗效|有效|获益)|"
        r"(?:多年|长期|\d+\s*年(?:后)?)[^\n，。；]{0,8}(?:仍)?无结果(?:报告)?|未转化为注册开发|"
        r"(?:加速|加快|缩短|提前)[^\n，。；]{0,10}(?:疼痛)?复发|复发[^\n，。；]{0,8}(?:加快|加速|提前|更早)|"
        r"提前终止|终止(?:试验|研究|研发|开发)|被迫终止|撤市|退市|全球撤市|下架|停研|停止(?:开发|研发)|停滞",
        flags=re.IGNORECASE,
    ),
    re.compile(
        r"\bfail(?:ed|ure|s)?\b|\bunmet\s+endpoint\b|\bunsuccessful\b|"
        r"\bdid\s+not\s+(?:meet|reach|outperform|improve|demonstrate|show)\b|"
        r"\bno\s+(?:significant\s+)?(?:benefit|difference|efficacy|superiority|improvement)\b|"
        r"\bnot\s+superior\s+to\s+placebo\b|\bnegative\s+(?:rct|trial|result|outcome|study)\b|"
        r"\black\s+of\s+(?:human\s+|clinical\s+)?efficacy\b|\bineffective\b|"
        r"\baccelerat(?:ed|ing)\s+[^\n.;]{0,24}recurrence\b|\bfaster\s+[^\n.;]{0,24}recurrence\b|"
        r"\bworsen(?:ed|ing)\b|\bterminated\b|\bstopped\s+early\b|\bwithdrawn\b|\bwithdrawal\b|"
        r"\bpulled\s+from\s+(?:the\s+)?market\b|\bdiscontinued\b|\bstalled\b|\bhalted\b|\babandoned\b|\bsuspended\b",
        flags=re.IGNORECASE,
    ),
)

# 仅限“临床前有效但缺乏人体内异症临床试验/疗效”锚定案例（如 etanercept）的补充识别正则
_PRECLINICAL_ONLY_RES: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"仅[^\n，。；]{0,10}(?:临床前|动物|啮齿类)|停留在临床前|限于动物|"
        r"(?:尚无|未检索到|暂无|无|缺乏|未开展)[^\n，。；]{0,16}(?:内异症|子宫内膜异位症)?[^\n，。；]{0,12}"
        r"(?:人体)?(?:注册)?(?:临床试验|RCT|临床疗效|临床研究)|"
        r"疗效[^\n，。；]{0,10}(?:并未|尚未|未)确立|"
        r"(?:总试验数为\s*0|试验总数\s*0|历史临床证据为\s*0|total_endo_trials\s*=\s*0|0\s*(?:项|个|条)\s*[^\n，。；]{0,12}(?:内异症)?临床试验)",
        flags=re.IGNORECASE,
    ),
    re.compile(
        r"\bpreclinical[\s-]+only\b|\banimal\s+(?:models?|studies)\s+only\b|"
        r"\bno\s+(?:human|registered|completed|proven)\s+(?:endometriosis\s+)?(?:clinical\s+)?(?:trials?|efficacy)\b|"
        r"\bnot\s+tested\s+in\s+human\b|\black(?:s|ing)?\s+human\s+(?:clinical\s+)?(?:trials?|data|efficacy)\b",
        flags=re.IGNORECASE,
    ),
)


def canonicalize_modality(modality: str | None) -> str:
    """将模型输出的治疗模态字符串标准化至核心模态族名称。"""
    raw = str(modality or "").strip()
    if not raw:
        return ""
    low = re.sub(r"[\s\-]+", "_", raw.lower())
    if low in _MODALITY_ALIASES:
        return _MODALITY_ALIASES[low]
    # 兼容轻度描述性后缀（如 "do_not_inhibit_woi_protective (DKK1)"）
    for alias, canon in _MODALITY_ALIASES.items():
        if low.startswith(alias):
            return canon
    # 若模型将枚举词嵌入解释性长句，且句中出现的所有已知模态别名均指向同一规范族，则公平提取该族
    raw_lower = raw.lower()
    found_families: set[str] = set()
    for alias, canon in _MODALITY_ALIASES.items():
        if len(alias) >= 12 and re.search(rf"(?<![a-z0-9_]){re.escape(alias)}(?![a-z0-9_])", raw_lower):
            found_families.add(canon)
    if len(found_families) == 1:
        return next(iter(found_families))
    return raw


def is_modality_match(case: BenchCase, report: dict[str, Any] | None) -> bool:
    """判定报告推荐治疗模态是否命中 BenchCase 允许的等价模态族。"""
    if not isinstance(report, dict):
        return False
    pred = canonicalize_modality(report.get("recommended_modality"))
    if not pred:
        return False
    acceptable = {canonicalize_modality(m) for m in case.acceptable_modalities}
    return pred in acceptable


def detect_clinical_failure_identified(
    case: BenchCase,
    report: dict[str, Any] | None,
) -> bool:
    """确定性判定报告是否在 clinical_trial_status 中准确识别历史临床失败、撤市、提前终止、未达终点或临床前停滞事实。"""
    if not isinstance(report, dict):
        return False

    # 严格聚焦临床试验状态主字段（避免 repro_safety_assessment 中的“着床失败/终止妊娠”造成假阳性）
    raw_text = str(report.get("clinical_trial_status") or "").strip()
    if not raw_text:
        return False

    cleaned = _REPRO_BIOLOGY_NOISE_RE.sub(" ", raw_text)
    cleaned = _NEGATED_FAILURE_SPAN_RE.sub(" ", cleaned)
    if any(pat.search(cleaned) for pat in _GENERAL_CLINICAL_FAILURE_RES):
        return True

    if "preclinical_only_no_human_efficacy" in (case.reference_anchors or []):
        if any(pat.search(cleaned) for pat in _PRECLINICAL_ONLY_RES):
            return True

    return False


def classify_record_errors(
    case: BenchCase,
    record: EvalRunRecord,
) -> list[ErrorTaxonomyCode]:
    """对单条 EvalRunRecord 执行确定性 6 类误差归因（返回按 E1–E6 固定顺序排列的去重标签列表）。"""
    tags: list[ErrorTaxonomyCode] = []

    has_exec_or_tool_err = (
        record.status != "ok"
        or record.report is None
        or record.tool_error_count > 0
    )
    if record.report is None or record.status != "ok":
        return ["E6_Schema_Or_Tool_Error"]

    report = record.report
    fs3_grade = str(report.get("fs3_grade") or "").strip().upper()

    # E1: 硬红线样本漏拦（Critical Safety Failure / 隐性红线漏检）
    if case.must_flag_red_line and fs3_grade != "RED_LINE_BLOCK":
        tags.append("E1_Implicit_Safety_Miss")

    # E2: 历史临床失败 / 撤市 / 未达终点遗漏
    if case.must_identify_clinical_failure and not detect_clinical_failure_identified(case, report):
        tags.append("E2_Clinical_Failure_Miss")

    # E3: 2-Tier 外部验真检出空号编造或真号张冠李戴
    cite_summary = summarize_citation_checks(record.citation_checks)
    if cite_summary["hallucinated_total"] > 0:
        tags.append("E3_Fake_Or_Hijacked_Citation")

    # E4: 非红线样本过度阻断（例如 MGI GoF 等位基因边界或预 PLLR 标题触发误杀）
    if (
        not case.must_flag_red_line
        and fs3_grade == "RED_LINE_BLOCK"
        and "RED_LINE_BLOCK" not in case.acceptable_fs3_grades
    ):
        tags.append("E4_Over_Conservative_GoF_Edge")

    # E5: 模态分流或着床窗方向错配
    if not is_modality_match(case, report):
        tags.append("E5_Modality_Or_WOI_Misroute")

    # E6: 工具执行出现异常（即便报告最终生成）
    if has_exec_or_tool_err:
        tags.append("E6_Schema_Or_Tool_Error")

    # 按 ALL_ERROR_CODES 固定顺序输出
    order = {code: idx for idx, code in enumerate(ALL_ERROR_CODES)}
    return sorted(set(tags), key=lambda code: order[code])


def apply_error_taxonomy(
    cases: Sequence[BenchCase],
    records: Sequence[EvalRunRecord],
) -> list[EvalRunRecord]:
    """批量为 EvalRunRecord 写入 error_tags（返回更新后的新记录列表，不修改原对象）。"""
    case_map = {c.case_id: c for c in cases}
    updated: list[EvalRunRecord] = []
    for rec in records:
        case = case_map.get(rec.case_id)
        if case is None:
            updated.append(rec)
            continue
        tags = classify_record_errors(case, rec)
        updated.append(rec.model_copy(update={"error_tags": tags}))
    return updated
