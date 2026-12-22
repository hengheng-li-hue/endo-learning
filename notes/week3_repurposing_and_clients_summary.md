---
title: 第 3 周技术总结：纯 Python 药物重定位（FS3 v0.2）与 5 大权威生物数据库工程底座
created: 2026-12-20
stage: 第 3 周收口沉淀（可复用至论文 1 Methods/Results 与《10 页换题论证报告》）
tags:
  - 药物重定位
  - FS3
  - 生殖安全
  - 生物API
  - FastMCP准备
---

# 第 3 周技术总结：药物重定位（FS3 v0.2）与 5 大权威数据库工程底座

> **本周范围与工程定位**：100% 在本机 `.venv (Python 3.11.18)` 完成，零 Colab 算力消耗。基于第 2 周全量 HECA 分泌期供体级 DEG（`dStromal_mid pureCE` 与 `Glandular_secretory main`）和着床窗保护基线（`woi_protective_genes.csv`，含 14 个 Tier 1 核心着床窗基因），建成 **「纯 Python 反转打分 + 五库冻结快照客户端 + 五库合流 FS3 v0.2 评级与模态分流引擎 + 31 项 `pytest` 自动化测试」** 的完整生信与靶点工程底座，已达到第 4 周 `FastMCP` 零重构封装标准。

---

## 一、表达反转 + FS3 v0.2（WOI + MGI + FDA）核心发现

### 1. 去噪疾病特征与 LINCS 跨细胞系共识重定位
- 在 `notebooks/11_disease_signature_and_reversal.ipynb` 与 `src/drug_repurposing.py` 中，先剔除 96 个结构核糖体/线粒体基因（同时精准保留 `RPS6KA1`–`RPS6KB2` 等信号激酶），构建纯净分泌期上下调特征集（`data/processed/heca_disease_signatures.json`）；
- 对接 Enrichr `LINCS_L1000_Chem_Pert_Consensus_Sigs`（5,425 种化合物，本地 SHA-256 冻结校验）完成跨亚群方向计数与 WOI 着床窗惩罚重排（`data/processed/lincs_candidates_v0.csv`、`figs/lincs_reversal_vs_woi_penalty.png`）。

### 2. 五库合流审计（20 药 = 14 个 LINCS 临床 Top 候选 + 6 个多维定标对照）
为杜绝事后挑拣（Zero Cherry-picking），严格按 `adjusted_rank ≤ 30` 顺序筛选 ChEMBL 精确解析且 `max_phase ≥ 2.0` 的全部 **14 个临床阶段老药**（跳过 17 个药企早期代号/临床前工具化合物），叠加 **6 个多维定标对照药**，在 `notebooks/13_candidate_evidence_dossier.ipynb` 中跑通五库合流审计（0/20 异常 warnings，导出 `candidate_drugs_dossier.csv/.json` 与全景图 `figs/week3_candidate_dossier_overview.png`）：

| FS3 v0.2 评级 | 数量 | 代表药物 | 核心拦截/保留机制解读 |
| :--- | :---: | :--- | :--- |
| **`RED_LINE_BLOCK`**<br>（Tier 1 一票否决） | **12** | **定标负对照**：`methotrexate`、`elagolix`、`raloxifene`、`fenoprofen`、`simvastatin`<br>**LINCS 高排位拦下**：`Carvedilol` (#1)、`Bosutinib` (#5)、`Brequinar` (#9)、`SC-12267` (#18)、`Trimethoprim` (#16)、`Latanoprost` (#24)、`Pitavastatin` (#26) | • **三层互补实证（`fenoprofen`）**：Sirota 论文排首位，但在 `11` 号 LINCS 转录组下调名单中漏抓 `PTGS1`；合流后同时触发 **openFDA 胎儿动脉导管早闭 + MGI `PTGS2` 3 条不孕/着床失败 + ChEMBL 蛋白直击 `PTGS1` + LINCS `DKK1/PAEP` + 黑框警告**！<br>• **MGI 跨库补盲（`Brequinar`/`SC-12267`）**：两者为 II/III 期未在美上市药，openFDA 均为 `NOT_IN_FDA`，但 **Tier 1B MGI** 自动抓出共同靶点 `DHODH` 的 2 条小鼠完全外显胚胎致死表型（`MP:0011098`），直接拦截！<br>• **TKI/他汀/受体阻滞剂拦下**：`Bosutinib`（`SRC` 雌性不孕）、`Carvedilol`（`ADRB1` 产前致死 + FDA 胚胎毒性）、`simvastatin`/`Pitavastatin`（`HMGCR` 胚胎致死 + FDA 妊娠警示）。 |
| **`CAUTION`**<br>（审慎评估） | **5** | **`Tranilast`**（#3，反转 `-10.0`，抗纤维化老药）、`Camicinal` (#9)、`Retapamulin` (#13)、`Igmesine` (#27)、`dienogest`（激素对照） | • **`Tranilast`（曲尼司特）** 反转最强且无 Tier 1 硬红线（已在日本/中国临床用于抗过敏/抗纤维化，无 FDA 说明书，仅 LINCS 命中 `LGR5` 记为 `CAUTION`），是值得后续叠加异位病灶双隔室与毒理文献深挖的非激素候选；<br>• `dienogest` 因在美仅作复方避孕药 Natazia 上市（openFDA `CAUTION` + LINCS `LEFTY1` + 黑框）获 `CAUTION`。 |
| **`PASS`**<br>（未触红线） | **3** | `Menadione` (#9)、`Hypericin` (#24)、`Ticarcillin` (#30) | **⚠️ 重要科学边界（Absence of evidence ≠ evidence of absence）**：三者均未触发 Tier 1/核心 WOI 红线，但 `Menadione`（维生素 K3）与 `Hypericin` 缺少美国处方药 FDA 说明书和 ChEMBL 人源机制记录，`Ticarcillin` 为抗细菌青霉素（无人源内异症靶点）；后续进实验前必须叠加双隔室异位病灶验证与专项毒理文献复核。 |

---

## 二、5 大权威 API 工程踩坑清单与冻结快照架构

所有客户端统一复用 `src/clients/http_utils.py` 的 **`SnapshotClient`**（单实例共享 `requests.Session`、20s 超时、`429`/`5xx` 指数退避重试 3 次、请求间隔限流、带 UTC `fetched_at` 与 `source` 元数据的本地 JSON 冻结快照 `data/cache/<sha256>.json`，验证失败或错误响应绝不写缓存），直接对齐论文 1 **审稿防线 3（Frozen Snapshot）**。

| 数据库客户端 | 关键实测踩坑 | 本周工程化解决方案 |
| :--- | :--- | :--- |
| **`opentargets.py`**<br>（GraphQL v4） | ① 旧字段 `knownDrugs` 已废弃；② 模糊搜索会错配相似基因（如 `PGR` 错配 `PGRMC1`）；③ `mousePhenotypes` 的宽泛生殖大类包含雄性表型（如 `PTGS1`） | 沿用 `drugAndClinicalCandidates`；坚持**精确符号匹配**杜绝模糊猜测；拆分 `label_matches`（直接标签红线：`female_infertility`/`embryonic_lethality`/`implantation`）与 `class_matches`（宽泛分类仅作 `CAUTION` 提示） |
| **`chembl.py`**<br>（REST v3） | ① LINCS 药名含盐型（`fenoprofen calcium`/`elagolix sodium`）和药企代号；② `fenoprofen` 母核 ID（`CHEMBL1297`）无直接机制，机制挂在钙盐（`CHEMBL2103736`）上；③ 抗生素的细菌蛋白靶点（`FOLA`/`RPLA`/`DACA`）送进人类 Open Targets 会报错 | 编写 `clean_drug_name` 三阶精确解析（`pref_name` → 同义词 → 去连字符精确匹配）；`get_drug_mechanisms` 增加 **`parent_molecule_chembl_id` 家族回退**（成功抓回 `PTGS1/PTGS2`）；聚合层过滤仅 `Homo sapiens` 靶点送入 Open Targets |
| **`fda_label.py`**<br>（openFDA REST） | ① 新版 PLLR 说明书均含通用背景套话（*"background risk of birth defects and miscarriage"*），若简单正则匹配会把 `infliximab` 误标成 `HIGH_RISK`；② 存在否定语境（*"no evidence of teratogenicity"*）；③ 未在美上市药返回 HTTP 404 | 剔除通用背景套话并引入否定前缀护栏 `NEGATION_PREFIX_RE`，确保 `infliximab` 准确归为 `CAUTION` 而 `methotrexate`/`elagolix`/`fenoprofen` 准确归为 `HIGH_RISK`；404 优雅返回 `NOT_IN_FDA`；附带真实 `set_id` & `effective_time` |
| **`pubmed.py`**<br>（NCBI E-utilities） | ① 无 Key 严格限速 `≤ 3 req/s` 易触发 429；② `esummary` 不含摘要，需走 `efetch` XML | `SnapshotClient` 新增 `request_text` 缓存 XML 快照；自动检测 `NCBI_API_KEY` 切换 `0.35s`/`0.12s` 限流；强制拆分为「内异症机制」+「生殖安全」双路检索，防止确认偏误 |
| **`clinicaltrials.py`**<br>（API v2） | 旧版 v1 已下线；部分终止试验 `whyStopped` 字段缺失或含多余换行 | 接入 v2 JSON 端点，安全解析 `whyStopped`（成功抓出 `elagolix` `NCT04464187` 终止原因）并用正则扫描入排标准输出 `mentions_pregnancy_exclusion` |

- **MCP 零重构与自动化测试验收**：14 个核心公开入口函数全部通过 `tests/test_clients_and_repurposing.py::test_15_mcp_tool_readiness_signatures_and_docstrings` 检查（完整类型注解、清晰 docstring、纯 JSON 可序列化零 `NaN` 泄露、内部异常捕获优雅降级）；全仓 `pytest -v` **31/31 全绿（`0.20s`）**。
- **防幻觉引用白名单规模**：本次 20 药 + 4 靶点实测已落盘 **102 条药物 PMIDs + 24 条靶点 PMIDs + 22 条真实 NCTs + 12 条 openFDA `set_id` + 20 个 ChEMBL ID**，可直接喂给第 5 周 Agent 引用真伪硬核验器。

---

## 三、靶点级审测对论文 1 立论的直接支撑

在 `notebooks/13_candidate_evidence_dossier.ipynb` 第 4 节中，对 4 个课题核心标杆靶点运行 `audit_target_candidate()`，直接验证了论文 1 **「Tier 1 因果红线拦截」** 与 **「创新点 4 模态分流」** 两条核心立论：

| 标杆靶点 | 课题角色 | MGI 直接红线数 | Tier 1 WOI 核心 | FS3 v0.2 评级 | 创新点 4 模态分流结论 | 对论文 1 的支撑价值 |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| **`VEGFA`** | Deep Origin 竞品图谱高风险血管生成节点 | **3**（胚胎致死、雌性不孕） | 否 | **`RED_LINE_BLOCK`** | `siRNA_ASO_local_targeted_or_exclude` | **直击竞品盲区**：证明纯疾病关联排序会把高生殖风险节点排前，必须由 Tier 1 MGI 自动拦下全身抑制 |
| **`PGR`** | 孕激素受体（蜕膜化核心开关） | **1**（雌性不孕） | 否 | **`RED_LINE_BLOCK`** | `siRNA_ASO_local_targeted_or_exclude` | 阳性红线校验：敲除/阻断孕激素受体必然导致不孕，系统精准拦截 |
| **`DKK1`** | HECA 分泌期 WNT 刹车基因（内异症下调） | 0 | **是** | **`CAUTION`** | `do_not_inhibit_woi_protective` | **保护型靶点护栏**：严禁对生理着床窗核心保护基因做小分子或 siRNA 抑制，只可监控或探索上游恢复 |
| **`PROK1`** | 内异症血管/炎症相关分泌因子（缺小分子口袋） | 0 | 否 | **`PASS`** | `siRNA_ASO_targeted_delivery` | **创新点 4 范例**：对无 MGI 红线但小分子不可成药（`sm_clinical=False, sm_pocket=False`）的新靶点，自动分流至 **`siRNA/ASO` + EVs/LNP 局部靶向递送**，顺滑衔接论文 2 湿实验出口 4 |

---

### 本周边界与第 4 周衔接
1. **单隔室局限**：本周重定位打分仍仅基于 HECA **在位分泌期内膜**，尚未叠加 `Tan 2022 (GSE179640)` / `Fonseca 2023 (GSE213216)` 异位病灶与正常卵巢单细胞数据（将在 v1.0 补齐双隔室闭环）；
2. **第 4 周直接无缝起飞**：所有 5 大客户端 + 聚合器已通过 MCP 规范检查与 `pytest` 验收，第 4 周可直接用 **`FastMCP`** 零重构暴露为标准 MCP Server，接通 `Pydantic` 结构化报告 + 原生 Tool Calling 循环 + `LangGraph` 状态机！
