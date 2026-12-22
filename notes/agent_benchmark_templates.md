---
title: 顶刊标杆模板预读笔记：Ferber (Nature Cancer 2025)、OriGene & TxAgent
created: 2026-12-20
updated: 2026-12-22
stage: 第 3–4 周三大架构标杆精读闭环（Ferber + OriGene + TxAgent，直接指导 LangGraph 状态机与论文 1 Fig. 1/4/5/6）
tags:
  - 顶刊模板
  - AI-Agent
  - MCP
  - Benchmark
---

# 顶刊标杆模板预读：Ferber (*Nature Cancer* 2025)、OriGene & TxAgent

> **精读目的**：在进入第 4 周 `FastMCP` + `LangGraph` 工程冲刺前，先吃透论文 1 最核心的两篇顶刊/标杆模板——**① 不重训大模型如何发 *Nature* 子刊（Ferber 2025）**，**② MCP 靶点发现架构与 Benchmark 如何设计（OriGene 2025/2026）**，把它们最值钱的“骨架招式”直接映射到 `EndoSafe-Agent`。

---

## 一、Ferber, Kather et al. (*Nature Cancer*, 2025)
- **标题与出处**：*Development and validation of an autonomous artificial intelligence agent for clinical decision-making in oncology*, *Nature Cancer* (2025), DOI: `10.1038/s43018-025-00991-6`。
- **核心架构（不训大一统模型，解耦“推理大脑”与“专业工具”）**：
  - 用 **GPT-4** 作为自主规划与调度中枢，挂载多类可独立验证的垂直肿瘤工具：病理图像分析（检测 MSI / *KRAS* / *BRAF* 突变）、影像分割（MedSAM）、结构化知识库与检索工具（**OncoKB**、**PubMed**、临床指南 RAG）；
  - **关键优势**：把“推理引擎”与“确定性专业工具”解耦，既降低幻觉，又让每个底层模块可独立做审计和监管验证。
- **评测与定量战绩（最核心的顶刊过审模板）**：
  - 在 **20 例复杂多步临床病例**上评测，要求 Agent 自主串联多工具完成推理；
  - **三层硬指标跃升**：
    1. **临床决策准确率**：裸 GPT-4 仅 **`30.3%`** → 挂载自主工具 Agent 后飙升至 **`87.2%–91.0%`**；
    2. **工具调用与执行成功率**：正确选择并调用工具达 **`87.5%–97%`**；
    3. **循证指南/文献引用遵循率**：按指令准确引用真实指南与文献达 **`75.5%–82.5%`**。
- **直接照搬到 `EndoSafe-Agent`（论文 1 Fig. 1 & Fig. 5）的 4 招**：
  1. **不拼算力重训 LLM，拼领域工具接地 + 确定性安全护栏**：我们的 5 大客户端 + FS3 v0.2 引擎本身就可独立单测（已 31/31 全绿），与推理 LLM 完全解耦；
  2. **先用“裸模型低分实证”立住动机**：对标其 `30.3% → 91.0%` 的强烈反差，我们在 `EndoDrug-Bench` 上先量化裸大模型在**隐性生殖禁忌漏检率**与**假 PMID/NCT 编造率**上的失守（Fig. 4），再秀 `EndoSafe-Agent` 的阶梯消融跃升（Fig. 5a）；
  3. **三层定量评测口径对齐**：工具调用准确率 + 循证引用真实性（我们进一步升级为**程序级白名单 0 幻觉硬核验**）+ 端到端保生育决策准确率；
  4. **小而精的高难度临床/转化评测集同样能发顶刊**：Ferber 用 20 例高复杂度多步案例即登 *Nature Cancer*，说明评测质量（多步串联、真实痛点、专家把关、误差剖析）远重于机械堆砌万条简单问答——我们 `v0.5` 先用 24 项高质量种子跑通，`v2.0` 扩至 80–150 项含双盲专家复核，含金量极高。

---

## 二、OriGene — Zhang, Zheng et al. (bioRxiv 2025/2026)
- **标题与出处**：*OriGene: A Self-Evolving Virtual Disease Biologist Automating Therapeutic Target Discovery*, bioRxiv `10.1101/2025.06.03.657658`（配套开源 **OrigeneMCP**）。
- **核心架构（多角色协同 + MCP 工具生态 + 模板演化）**：
  - **5 角色闭环**：`Coordinator`（问题拆解）→ `Planning`（路线规划）→ `Reasoning`（多模态推理）→ `Critic`（逻辑/约束审查过滤噪声）→ `Reporting`（透明证据链报告）；
  - **MCP 工具层（OrigeneMCP）**：通过标准 **Model Context Protocol** 接入 600+ 生物工具/数据库（ChEMBL、Open Targets、PubMed、ClinicalTrials、UniProt、DepMap 等），并结合知识图谱 Tool RAG 动态按需选工具，避免上下文爆炸；
  - **双层自演化**：单次查询迭代修正 + 跨任务沉淀高质量“思考模板（thinking templates）”。
- **评测基准与湿实验闭环**：
  - 自建 **TRQA（Target Research Question-Answering，~1,900–2,000 题）**，拆分为 **`TRQA-lit`**（基础生物/机制/药理文献题）与 **`TRQA-db`**（竞品管线与临床数据库题）两类，横评前沿 LLM 与人类领域专家；
  - **转化深挖范例**：自主提名并在肝癌/结直肠癌类器官与肿瘤切片中验证未充分探索靶点（如 *GPR160*、*ARG2*）。
- **直接照搬到 `EndoSafe-Agent`（第 4–6 周与论文 1 Fig. 1 / 4 / 6）的 4 招**：
  1. **用标准 `FastMCP` 暴露工具**：下周直接把本周已体检通过的 5 大客户端 + FS3 封装为 `EndoSafe-MCP`，工具描述清晰、按场景分组，不走脆弱正则解析；
  2. **把 OriGene 的 `Critic` 角色硬化为确定性“生殖安全红线关卡”**：通用 Critic 仍依赖 LLM 软判断，而我们用 **`LangGraph` 4 步确定性状态机 + FS3 v0.2 + 引用白名单硬核验**，把最致命的生殖红线与假引用交给确定性代码兜底；
  3. **借鉴 `TRQA-lit` vs `TRQA-db` 的双维评测切分**：`EndoDrug-Bench` 既测数据库事实（ChEMBL 分期、ClinicalTrials 终止状态、openFDA 妊娠标签、MGI 表型——对应 `db`），又测文献机制与生殖毒理权衡（对应 `lit`）；
  4. **差异化定位鲜明**：OriGene 面向广谱肿瘤杀伤靶点发现（无育龄女性保生育约束）；`EndoSafe-Agent` 垂直切入**育龄女性慢病“控病 vs 保生育”双目标约束**，并内建「老药重定位 vs `siRNA/ASO` 靶向递送」模态分流，完美避开正面同质化竞争！

---

## 三、TxAgent — Gao, Zitnik et al. (arXiv:2503.10970, Harvard Medical School 2025)
- **标题与出处**：*TxAgent: An AI Agent for Therapeutic Reasoning Across a Universe of Tools*，预印本 `arXiv:2503.10970`（Shanghua Gao, Richard Zhu, Zhenglun Kong, Ayush Noori, Marinka Zitnik 等，哈佛医学院）。
- **核心架构（ToolUniverse 211 工具生态 + ToolRAG 动态检索 + 多步治疗安全推理）**：
  - **ToolUniverse**：整合 **211 个专家设计的生物医药工具**，涵盖自 1939 年以来全部美国 FDA 获批药物说明书（openFDA）、药代动力学（PK）指标、Open Targets 靶点知识与临床循证资源；
  - **ToolRAG**：用专门的检索模型根据当前临床推理步骤动态筛选并调用结构化工具，避免把上百个工具 Schema 一次性塞爆上下文；
  - **多步治疗安全与禁忌推理**：显式拆解**分子/药代/临床级药物相互作用（DDI）**、**共病与妊娠/年龄/遗传驱动的禁忌证（Contraindications）**及个体化治疗权衡，拒绝大模型靠静态参数“一步盲答”。
- **评测设计亮点**：
  - 构建 5 套分层基准（`DrugPC`、`BrandPC`、`GenericPC`、`TreatmentPC`、`DescriptionPC`），专门检验 Agent 在**商品名、通用名、盐型与长段临床描述**之间的泛化稳定性，而非只刷标准药名题。
- **直接映射到 `EndoSafe-Agent`（第 4 周周五 `LangGraph` 状态机与论文 1）的 4 招**：
  1. **高风险垂直场景用「不可跳过确定性状态机」取代纯自由 ToolRAG**：面对 211 个广谱工具时 ToolRAG 很合适，但在育龄期内异症保生育审计（聚焦 12 个 `EndoSafe-MCP` 工具）中，自由 ReAct/ToolRAG 仍可能偷懒漏查 FDA 标签或 MGI 敲除表型；因此我们用 **`LangGraph` 4 步强顺序状态机**（机制溯源 → 临床排查 → 生殖红线过滤 → 模态分流与报告生成）确保每道安全安检口 100% 强制打卡；
  2. **把 TxAgent 的“FDA 上市药禁忌推理”升级为“跨库补盲 + 组织特异性着床窗保护”**：TxAgent 强于 1939 年以来的美国 FDA 获批老药，但面对未在美上市的在研/海外老药（如 `Brequinar`、`SC-12267`、`Tranilast`）会遇到 `NOT_IN_FDA` 盲区；`EndoSafe-Agent` 通过 **Tier 1B MGI 小鼠基因敲除直接表型 + Tier 2 HECA 分泌期着床窗（WOI）保护基线** 实现跨库补盲，精准切入 TxAgent 未覆盖的“未上市重定位 + 妇科保生育”空白带；
  3. **吸纳 `BrandPC`/`GenericPC` 名称鲁棒性教训**：我们的 `ChEMBL` 去盐/母核回退与 `openFDA` 多字段检索（`generic_name` → `substance_name`）已从底层解决盐型与别名对齐问题，后续扩充 `EndoDrug-Bench` 时也可纳入研究代号（如 `SC-12267`）检验泛化；
  4. **确定性工具事实与 LLM 推理文案显式解耦**：在 `AuditState` 中把工具证据、确定性锁死评级（`locked_fs3_grade` / `locked_modality`）和真实白名单 ID 与 LLM 生成报告严格隔离，既复刻 TxAgent 的多步可追溯优势，又为周六 **0 假引用硬核验护栏** 打牢底座。

---

## 四、三大标杆（Ferber + OriGene + TxAgent）对第 4–6 周的架构总映射
1. **架构演进路径清晰闭环**：第 4 周周三原生 50 行 Tool Loop 吃透底层 → 周四 `FastMCP` 12 工具标准封装（对标 OriGene/TxAgent 工具解耦）→ 周五 **`LangGraph` 4 步不可跳过确定性安全状态机**（把 OriGene `Critic` + TxAgent 禁忌排查硬化为确定性关卡）→ 周六 **程序级引用白名单 0 幻觉护栏 + `Discovery`/`Audit` 双入口**；
2. **评测从第 1 天就绑定冻结快照**：借鉴 Ferber 的模块化可验证思想，第 3 周 `data/cache/` 的 `fetched_at` 快照机制就是论文 1 复现 Table 2 与第 5 周 3 层 Eval Harness 的核心基石。
