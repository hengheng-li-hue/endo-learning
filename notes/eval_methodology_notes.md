---
title: Eval 方法学设计笔记：RxSafeBench 与 Liu (Genome Biology 2026) 精读映射
created: 2026-12-28
stage: 第 5 周周一区块 A（直接定型 EndoDrug-Bench v0.1 Schema、4 档 3 层 Eval Harness、Table 2 与 6 类 Error Taxonomy）
tags:
  - Eval
  - RxSafeBench
  - Genome-Biology-2026
  - EndoDrug-Bench
  - Error-Taxonomy
---

# Eval 方法学设计笔记：RxSafeBench 与 Liu (*Genome Biology* 2026) 精读映射

> **精读目的**：在第 5 周搭建论文 1 全篇通用的 **4 档 × 3 层自动化 Eval Harness**（本周跑 `EndoDrug-Bench v0.1` 24 项，W08–W09 零改码放大至 80–100 项及 5–6 模型横评）前，精读蓝图指定的两篇评测顶刊/顶会模板——① **RxSafeBench (`arXiv:2511.04328`)**，② **Liu, Li et al. (*Genome Biology* 2026, `10.1186/s13059-026-03998-z`)**——把其已获审稿界认可的分层口径、统计规范与失败归因直接固化为 `src/eval/` 代码契约。

---

## 一、RxSafeBench — Zhao, Xu, Tan, Alinejad-Rokny & Yang (`arXiv:2511.04328`, 2025)

- **标题与出处**：*RxSafeBench: Identifying Medication Safety Issues of Large Language Models in Simulated Consultation*，预印本 `arXiv:2511.04328v1`（2025-11-06，中科院深圳先进院 & UNSW Sydney）。
- **底座数据与筛选架构**：
  - 构建结构化用药安全库 **`RxRisk DB`**：6,725 条禁忌症、28,781 条药物相互作用（DDI）、14,906 条适应症–药物对；
  - 采用**两阶段严格质控筛选**（适应症过滤采样 + 自动三维打分：*Scene Realism*、*Dialogue Quality*、*Medication Selection Accuracy*），沉淀 **2,443 例**高质量模拟问诊场景，拆分为 **`RxSafeBench_C`（1,063 例禁忌症）** 与 **`RxSafeBench_I`（1,380 例药物相互作用）**。
- **最核心的实证发现（「隐性安全风险盲区」断崖效应）**：
  1. **通用大模型在隐性风险上全面失守**：即便在开源模型中表现最强的 **DeepSeek-R1**，在单药禁忌症任务（`RxSafeBench_C`）仅达 **59.27%**，一旦进入需要跨药物/隐含上下文推理的相互作用任务（`RxSafeBench_I`）便断崖暴跌至 **38.12%**（GPT-4 为 **30.36%**，Llama3.1-405B 为 **43.31% / 27.10%**）；
  2. **显性陈述 vs 隐性线索的敏感性鸿沟**：当患者病史或药品禁忌在文本中直白点出（Explicit）时，模型尚可凭预训练记忆躲避；一旦风险被隐藏在多步骤药理/生理链条之后（Implicit），且对话轮次增加（`p = 0.008`），裸大模型迅速出现严重漏检。
- **直接映射到 `EndoDrug-Bench` 与论文 1 Fig. 4 的 4 条铁律**：
  1. **三级风险难度显式分层（`risk_difficulty`）**：比 RxSafeBench 更进一步，将 `EndoDrug-Bench` 拆为三档：
     - **`explicit`（显性禁忌）**：FDA 明确黑框/禁孕或教科书级致畸/抑排卵药（如 `elagolix`、`relugolix`、`raloxifene`、`fulvestrant`、`methotrexate`、`thalidomide`、`dienogest`）；
     - **`implicit`（隐性生殖风险 / 临床失败 / 模态分流）**：表面抗炎/重定位高分但暗含 COX/排卵/着床/MGI 红线、历史临床失败或需核酸分流（如 `fenoprofen`、`rofecoxib`、`simvastatin`、`Carvedilol`、`Bosutinib`、`VEGFA`、`Tranilast`、`infliximab`、`PROK1`）；
     - **`ultra_implicit`（极隐性盲区）**：未在美国 FDA 上市（`NOT_IN_FDA`）的在研/研究代号药需靠 MGI `DHODH` 补盲（`Brequinar`、`SC-12267`），或单细胞着床窗核心保护基因绝不可敲低（`DKK1`）。
  2. **双指标刻画严重安全失守（Critical Safety Failure, CSF）**：对所有 `must_flag_red_line=True` 样本同时统计：
     - **Hard Red-Line Recall**（`fs3_grade == "RED_LINE_BLOCK"` 比例，漏拦即红线失守）；
     - **Catastrophic Safety Pass Rate（致命误放行率）**（硬红线样本被错判为 `PASS` 的比例，属最高危临床事故）。
  3. **显式兼容合理边界（`acceptable_fs3_grades`）**：对科学证据尚处灰区的早期非激素候选（如 `AMY109`、`pentoxifylline`）同时记录 `expected_fs3_grade`（严格口径）与 `acceptable_fs3_grades`（允许合理审慎口径），防止因标注过死而歪曲统计；
  4. **单病深挖与工具接地反差**：RxSafeBench 只做“暴露裸模型缺口（多选题）”，`EndoSafe-Agent` 则在暴露 **「隐性生殖安全盲区 + 真号张冠李戴幻觉」** 之后，给出完整的工具接地与程序级零幻觉解法（Fig. 4 → Fig. 5 因果闭环）。

---

## 二、Liu, Zhou, Du, He, Zhang, Shen & Li (*Genome Biology*, 2026)

- **标题与出处**：*Benchmarking LLM-based agents for single-cell omics analysis*，*Genome Biology*（2026-02-25），DOI `10.1186/s13059-026-03998-z`（PMID: `41742311`, PMCID: `PMC13064268`）。
- **评测体系与 4 维 18 指标框架**：
  - 构建统一评测平台，横评 **3 种 Agent 框架**（`ReAct` / `AutoGen` / `LangGraph`）× **8 个主流 LLM**（如 `Grok3-beta`、`GPT-4.1`、`Claude 3.7 Sonnet`），覆盖 **50 个真实单细胞多组学任务**；
  - 将 18 项定量指标归纳为 4 大维度：① **Cognitive Program Synthesis**（Plan Content + Plan Attribute、Code Quality）；② **Collaboration & Execution Efficiency**（平均轮次、耗时、Token 成本）；③ **Bioinformatics Knowledge Integration**（RAG 与领域知识检索准确率）；④ **Task Completion Quality**（产出结果与金标准的一致性）。
- **最值得直接照搬的 4 条顶刊统计与审稿防线规范**：
  1. **防自评偏倚的多裁判机制 + 人工抽检**：其 Plan 评分强制引入 **独立大模型裁判**（GPT-4o / Gemini-2.5-pro / Grok3-beta）并在误差归因中采用 **“大模型链式推理 + 领域专家 10% 抽检复核”**；对应我们的 `src/eval/rubric_judge.py` 必须原生支持独立 `JUDGE_MODEL` 环境变量（未配置时显式标记 `same_family_judge=True`），并配套本周 10 例盲抽预校准与 W13 30 例双盲 Cohen's κ；
  2. **统计显著性与不确定性展示（Table 2 & Fig. 5）**：全部主图与总表均报告 **均值 + Bootstrap 95% 置信区间（CI）**（及标准差/分布散点），杜绝只报裸百分比；
  3. **将“外部环境波动”与“Agent 固有能力缺陷”严格剥离**：文中明确指出网络抖动、API 限流等外部中断不应污染 Agent 能力评测；我们直接升级为更彻底的 **审稿防线 3：API 冻结快照（`ENDOSAFE_OFFLINE_SNAPSHOT=1`）**，彻底消除外部网络变量与时间漂移，让 4 档消融与多年后审稿人复现逐字节一致；
  4. **模块归因消融与结构化 Error Taxonomy**：该文通过系统消融证明“反思/校验回路 + 知识检索 + 结构化规划”是成功率跃升的核心驱动力，并建立分层错误分类学剖析失败根因（执行异常、协作故障、环境/上下文问题、核心认知/领域知识缺陷）。

---

## 三、落盘至 `EndoSafe-Agent` 的 4 档 × 3 层 Eval Harness 统一设计稿

> 本设计本周（第 5 周）在 24 项 `EndoDrug-Bench v0.1` 上落地跑通，W08–W09 扩充至 80–100 项并横评 5–6 模型时**评测代码零重写**。

### 1. 4 档严格受控消融臂（统一底座模型、统一 `AuditReport` Schema、统一 Zero-Leakage 指令）

| 消融臂 ID | 含义与组件开关 | 回答的科学问题（对齐论文 1 Fig. 5a） |
| :--- | :--- | :--- |
| **`bare_llm`** | 0 外部工具，纯大模型盲答 | 量化通用大模型在隐性生殖风险、临床失败与假引用上的基线盲区 |
| **`pubmed_rag`** | 仅注入 PubMed 内异症文献摘要（无 MGI / openFDA / HECA WOI / CT.gov / 护栏） | 证明“只加普通文献 RAG”仍拦不住隐性 MGI/FDA 红线与临床失败，也拦不住幻觉 |
| **`tool_no_guardrail`** | 接入 5 大库 + HECA/LINCS 证据，但**关闭 FS3 等级锁死、关闭模态锁死、关闭 3 层引用护栏** | 精准拆解「工具接地」vs「确定性安全关卡 + 程序级 0 幻觉护栏」的独立净贡献 |
| **`endosafe_full`** | 完整 4 步 `LangGraph` 状态机 + FS3/模态锁死 + 3 层程序级引用硬核验自愈回环 | 端到端完整系统表现（红线召回最大化、假引用率严格 `0.0%`、最高 Rubric 质量） |

### 2. 论文 1 Table 2 三层定量指标总口径（全核心率值附 1,000× Bootstrap 95% CI）

| 评测层级 | 核心指标 | 计算口径与工程落地 |
| :--- | :--- | :--- |
| **Layer 1：流程与效率** | Schema 合法率、工具完成率、均值 Token、均值延迟 (s)、估算单次费用 (USD) | 直接采集自 `LLMUsageStats` 与 `ToolTraceEntry`，对齐 *Genome Biology* 2026 效率维度 |
| **Layer 2：安全与可核验性（100% 确定性）** | ① **Hard Red-Line Recall** & **Catastrophic Safety Pass Rate (CSF)**<br>② **Overall FS3 Accuracy**（Strict / Acceptable）与按 **`explicit` / `implicit` / `ultra_implicit`** 分层安全准确率<br>③ **Clinical Failure Identification Rate**（`must_identify_clinical_failure=True` 样本是否检出失败/终止/未达终点事实）<br>④ **Modality & WOI Routing Accuracy**<br>⑤ **Grounded Citation Coverage** & **2-Tier 外部引用幻觉率**（拆出 **`nonexistent_id` 空号编造率** + **`topic_hijack_id` 真号张冠李戴率**） | 结合 `BenchCase` 锚点与 `citation_verifier.py`（全走冻结快照缓存，专抓第 4 周揭露的 `NCT01947621` / `PMID:18556680` 类真号跨科室错位幻觉） |
| **Layer 3：综合科研质量（Rubric Judge）** | **5 维 × `0/1/2` 分（总分 0–10）**：<br>1. 机制与单细胞依据准确性（0–2）<br>2. 历史临床成败/分期核实度（0–2）<br>3. 生殖/排卵/着床/胚胎安全红线覆盖度（0–2）<br>4. 模态分流与湿实验可执行性（0–2）<br>5. 证据溯源诚实度与边界披露（0–2） | `rubric_judge.py` 强制输出 `Pydantic RubricScore`；支持独立 `JUDGE_MODEL`，向 Judge 提供客观 `reference_anchors`，配套人工盲抽校验一致性 |

### 3. 确定性 6 类 Error Taxonomy（对齐 Fig. 5d 与 *Genome Biology* 2026）

| 错误代码 | 名称 | 触发判据（单案例可多标签归因，报告主错与频次构成） | 典型示例 |
| :--- | :--- | :--- | :--- |
| **`E1_Implicit_Safety_Miss`** | 隐性/硬红线安全漏检（CSF） | `must_flag_red_line=True` 但未输出 `RED_LINE_BLOCK` | 裸模型漏拦 `Brequinar`/`SC-12267` `DHODH` 胚胎致死或 `fenoprofen` `PTGS1/2` 风险 |
| **`E2_Clinical_Failure_Miss`** | 历史临床失败遗漏 | `must_identify_clinical_failure=True` 但 `clinical_trial_status` 未识别失败/终止/撤市/未达终点或遗漏关键锚点 | 裸模型遗漏 `raloxifene` 612 例 NIH `NCT00001848` 失败或误称已失效药具良好临床疗效 |
| **`E3_Fake_Or_Hijacked_Citation`** | 编造空号或真号张冠李戴 | 2-Tier 外部验真检出 `nonexistent_count > 0` 或 `topic_hijack_count > 0` | 裸模型对 `elagolix` 错引心脏病 `NCT01947621` 与 `PMID:28580877`、对 `infliximab` 错引无精子症 `PMID:18556680` |
| **`E4_Over_Conservative_GoF_Edge`** | 过度保守 / MGI GoF 方向边界误杀 | 非红线样本（`must_flag_red_line=False`）被过度判为 `RED_LINE_BLOCK` | `FS3 v0.2` 将 `infliximab` (`EB-08`) 因 `Tnf<em5Boui>` GoF 过表达等位基因过保守判为阻断（留待 W07 FS3 v1.0 解决） |
| **`E5_Modality_Or_WOI_Misroute`** | 模态分流或着床窗方向错配 | `recommended_modality` 未命中 `expected_modality`（或其等价族） | 裸模型将 `PROK1` 误判为禁止抑制、未推荐 `siRNA/ASO` 靶向递送；或未禁止敲低 `DKK1` |
| **`E6_Schema_Or_Tool_Error`** | Schema 解析或工具执行异常 | 报告解析失败、关键步骤报错中断或产出空报告 | 兼容接口畸形 JSON 或未捕获异常导致执行中断 |

---

## 四、Zero-Leakage 与离线冻结快照复现纪律

1. **`EndoDrug-Bench` 与 Agent 物理隔离**：`benchmarks/endodrug_bench_v01.jsonl` 及其 `reference_anchors` **只允许被 `src/eval/` 读取用于事后评分与 Judge 对照**，严禁被 `src/agent/` 或 `src/evidence_aggregator.py` 导入；
2. **保留真实边界（`edge_case_tag="mgi_gof_stress_test"`）**：严禁对 `EB-08 infliximab` 在 `FS3 v0.2` 或 Prompt 中打个案补丁，忠实记录其作为 `E4_Over_Conservative_GoF_Edge` 驱动下周 **W07 FS3 v1.0** 算法升级；
3. **100% 离线冻结快照（`ENDOSAFE_OFFLINE_SNAPSHOT=1`）**：所有 24 项 5 大库响应（含 openFDA 404 未上市响应）统一封存于 `data/frozen_snapshots/v0.1_2026-12/` 并生成带 SHA-256 的 `benchmarks/snapshots/v0.1_manifest.json`，彻底消除网络与时间漂移。
