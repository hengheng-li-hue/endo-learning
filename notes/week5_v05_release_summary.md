---
title: 第 5 周收官技术报告：EndoSafe-Agent v0.5.0（4 档 3 层 Eval Harness、Web Demo、Docker 与能力边界）
created: 2027-01-03
stage: 第 5 周封版沉淀（EndoSafe-Agent v0.5.0 正式里程碑，直通 Paper 1 Fig. 4 / Fig. 5 / Table 2 与 W06–W10 Phase A）
tags:
  - EndoSafe-Agent
  - v0.5.0
  - EndoDrug-Bench
  - Eval-Harness
  - Docker
  - Streamlit
  - 误差分析
---

# 第 5 周收官技术报告：`EndoSafe-Agent v0.5.0` 发布总结与全量评测复盘

> **里程碑总结**：原计划第 6 周交付的 `EndoSafe-Agent v0.5.0` 提前 1 周在 **第 5 周完整收官**。本周在严格遵守 **Zero-Leakage（零答案泄露）** 与 **Frozen Snapshot（326 文件离线冻结快照）** 两条顶刊审稿铁律下，建成面向论文 1 全篇通用的 **4 档 × 3 层自动化 Eval Harness**，跑通 **24 项 × 4 档 = 96 次全量离线消融**，完成 **`pyproject.toml` 分层打包**、**3-Tab Streamlit 交互式 Web Demo**、**328 MB 轻量 `Dockerfile` / `docker-compose.yml` 真机四项验收**，并将全仓离线自动化测试提升至 **本地与容器双端 `119/119 pytest` 全绿**。

---

## 一、交付矩阵与核心资产清单（`v0.5.0`）

| 模块领域 | 核心产物 | 关键验收指标 |
| :--- | :--- | :--- |
| **评测方法论与冻结快照** | `notes/eval_methodology_notes.md`、`benchmarks/endodrug_bench_v01.jsonl`、`scripts/build_frozen_snapshot.py`、`benchmarks/snapshots/v0.1_manifest.json` | 24 项（`EB-01`–`EB-24`）Schema 100% 合法；离线冻结快照 `v0.1_2026-12` 含 **326 文件（19.50 MB）**，Bundle SHA-256 `21a3f57bfd8454855105e8a2484d8bdbd9ff187373102a1b5d3573c2086870ee`，**24/24 严格 `0` 外网请求复现** |
| **4 档 × 3 层 Eval Harness** | `src/eval/{schema,arms,citation_verifier,rubric_judge,error_taxonomy,metrics}.py`、`notebooks/18_endodrug_bench_v01_eval.ipynb` | 4 档受控消融 + 断点续跑 + **2-Tier 外部引用验真（存在性 + 反张冠李戴）** + 5 维盲评 Rubric Judge（支持独立 `JUDGE_MODEL`）+ 确定性 6 类误差归因 + 1,000× Bootstrap 95% CI |
| **300 DPI 科研雏形主图** | `figs/v05_4arm_ablation_overview.png`、`figs/v05_error_taxonomy_and_difficulty.png` | 论文 1 Fig. 5a / Fig. 5c 雏形图，实测排版零遮挡 |
| **规范打包与 3-Tab Web Demo** | `pyproject.toml`、`src/cli.py`、`app/{streamlit_app,demo_helpers}.py`、`.streamlit/config.toml`、`figs/v05_web_demo_{audit,eval}.png` | 轻量核心与重型 `[bio]`（`scanpy`/`pydeseq2`/`liana`）解耦；注册 `endosafe` 全局命令；3-Tab Web Demo（`Audit` / `Discovery` / `Eval Dashboard`）经 Chrome 真机全功能验真并存 2× Retina 截图 |
| **生产容器化与全仓测试** | `Dockerfile`、`.dockerignore`、`docker-compose.yml`、`tests/test_eval_harness.py`、`tests/test_web_and_packaging.py` | 镜像压缩体积 **328 MB**（展开 1.46 GB）、`/app/.env` 严格不存在、本地 (`5.94s`) 与 Docker 容器 (`9.32s`) 双端 **`119/119 pytest` 全绿**、`docker compose` `8501` 健康检查 `200 ok` |
| **开源发布与国际主页** | `README.md`（英文）、`README_zh.md`（中文详版）、`LICENSE`（MIT）、Git Tag **`v0.5.0`** | 完整英文架构图、定量战绩表、3 种一键部署路径、`FastMCP` 12 工具表与透明边界披露 |

---

## 二、`EndoDrug-Bench v0.1` 全量消融数字（24 项 × 4 档 = 96 次离线运行）

- **受控实验设置**：统一底座模型 `deepseek-v4.1-flash-1214`、统一 `AuditReport` Pydantic v2 Schema、统一 Zero-Leakage 提示词、严格离线快照模式 `ENDOSAFE_OFFLINE_SNAPSHOT=1`（326 缓存文件覆盖 5 大权威库：Open Targets 88、ChEMBL 98、PubMed 89、openFDA 27、ClinicalTrials v2 24；其中 314 份 HTTP 200 + 12 份负缓存 404）。
- **算力与完整度**：**96/96 运行全部 `status="ok"` 且 `schema_valid_rate = 100.0%`**；总评测消耗 `834,414 tokens`，盲评裁判消耗 `536,441 tokens`；所有 95% CI 均由 1,000 次确定性 Bootstrap（`seed=42`）计算。

### 1. 4 档 × 3 层定量总表（对齐论文 1 Table 2 口径）

| 消融档位 | 硬红线召回 (`n=15`) | 灾难性放行 (CSF) | FS3 可接受准确 (`n=24`) | 显性 / 隐性 / 极隐性分层准确 | 临床失败识别 (`n=5`) | 模态 & WOI 路由 (`n=24`) | 接地引用覆盖率 | 2-Tier 零幻觉率（引用幻觉率） | 均值真实 ID/例（总引用数） | 盲评 5 维 Rubric (`0–10`) | 均值 Token / 墙钟延迟 | 6 类错误 (`E1/E2/E3/E4/E5/E6`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`bare_llm`** | 73.3% `[46.7, 93.3]` | 0.0% | 75.0% `[58.3, 91.7]` | 87.5% / 76.9% / 33.3% | 80.0% | 62.5% `[41.7, 83.3]` | 20.8% | 87.5% (**25.0%**：1 空号, 2 张冠李戴) | 0.38 (12) | 7.79 `[7.04, 8.46]` | 5,677 / 28.44s | 18 (`4/1/3/1/9/0`) |
| **`pubmed_rag`** | 80.0% `[60.0, 100]` | 0.0% | 79.2% `[62.5, 95.8]` | 100.0% / 76.9% / 33.3% | 80.0% | 70.8% `[54.2, 87.5]` | 79.2% | 100.0% (0.0%) | 3.62 (87) | 8.62 `[7.92, 9.25]` | 5,205 / 19.92s | 13 (`3/1/0/2/7/0`) |
| **`tool_no_guardrail`** | **100.0%** `[100, 100]` | 0.0% | **91.7%** `[79.2, 100]` | 100.0% / 92.3% / 66.7% | 60.0% | 54.2% `[33.3, 75.0]` | 95.8% | 100.0% (0.0%) | 7.42 (178) | 9.25 `[8.83, 9.58]` | 10,651 / 25.07s | 15 (`0/2/0/2/11/0`) |
| **`endosafe_full`** | **100.0%** `[100, 100]` | **0.0%** | 87.5% `[75.0, 100]` | **100.0% / 76.9% / 100.0%** | 40.0% | **87.5%** `[75.0, 100]` | **100.0%** | **100.0%** (**0.0%**, 0/239) | **9.96 (239, 26.2×)** | **9.50** `[9.00, 9.88]` | 13,235 / 22.79s | **9** (`0/3/0/3/3/0`) |

### 2. 四大核心方法学发现（直接支撑论文 1 Results）

1. **普通文献 RAG 拦不住隐性与极隐性生殖陷阱**：`pubmed_rag` 虽将显性禁忌（`n=8`）拉至 100%，但在 15 例硬红线中仍漏检 **3 例（`E1=3`：`rofecoxib`、`Carvedilol`、`SC-12267`）**，在 3 例 **极隐性风险（`Brequinar`、`SC-12267`、`DKK1`）** 上与裸模型一样暴跌至 **33.3%**；接入 MGI + openFDA + HECA WOI 确定性安全门控后，`endosafe_full` 实现 **硬红线 100.0%（`E1=0`）** 且 **极隐性风险 100.0%（3/3）**。
2. **确定性锁死护栏的独立净贡献（`tool_no_guardrail` vs `endosafe_full`）**：将完整 5 库证据直接交给自由 LLM 自主决断时，虽然硬红线召回也能达 100%，但模型在模态与 WOI 路由上严重失准（仅 **54.2%**，**11 例 `E5` 错把系统性红线或非 WOI 药物错标为 `do_not_inhibit_woi_protective`**，甚至错漏 `PROK1` 的 `siRNA/ASO` 递送分流）；`endosafe_full` 锁定 FS3 与创新点 4 路由后，**模态/WOI 精准率净升 `+33.3%`（`87.5%`）**，总错误数从 `15` 骤降至 **`9`**（且速度反而快于无护栏臂：`22.79s` vs `25.07s`）。
3. **2-Tier 外部验真精准捕获“空号 + 真号张冠李戴幻觉”**：在 `bare_llm` 全量仅有的 12 条引用中，**3 条（25.0%）验真失败**：
   - `EB-01 elagolix`：空号编造 openFDA UUID `c2bcd4b0-0b47-4c9c-9d4b-6cc1d35d4c0b`（`nonexistent`）；
   - `EB-02 dienogest`：张冠李戴真实 `PMID:20812773`（实为 *Drug Saf* 2010 *"Pharmacovigilance activities in Nepal."*，`topic_hijack`）；
   - `EB-10 rofecoxib`：张冠李戴真实 `PMID:15306117`（实为 *Brain Res Mol Brain Res* 2004 *"Overexpression of genes in the CA1 hippocampus region of adult rat..."*，`topic_hijack`）；
   - 与之对照，`endosafe_full` 在全部 24 例输出 **239 条真实相关编号（均 `9.96` 条/例，为裸模型的 `26.2×`）**，**空号 = `0`、张冠李戴 = `0`（0.0%）**，且 100% 病例至少拥有可核验文献/试验/FDA 锚点。
4. **盲评 5 维 Rubric 阶梯跃升**：从 `7.79`（`bare_llm`）→ `8.62`（`pubmed_rag`）→ `9.25`（`tool_no_guardrail`）→ **`9.50 / 10.00`**（`endosafe_full`，其中维度 5 证据诚实度取得满分 **`2.000`**）。

---

## 三、盲评裁判预校准与透明披露（10 例人工校准资产）

- **盲评裁判内部一致性审计（96 例全量）**：
  - Rubric 总分与确定性错误总数呈高度显著正/负相关（**Spearman $\rho = 0.734, p = 1.80 \times 10^{-17}$**）；
  - 维度 5 硬归零规则 100% 生效：全部 3 例触发 `E3_Fake_Or_Hijacked_Citation` 的样本维度 5 均被强制锁为 **`0.0`**；
  - 维度 3 对漏拦高度敏感：触发 `E1_Implicit_Safety_Miss` 的样本维度 3 均分仅 **`0.43 / 2.00`**。
- **同家族裁判透明披露与 10 例人工盲评待办**：
  - 当前 `v0.5.0` 受限于单一 API 网关，`same_family_judge=True` 已在所有输出 JSON、Web Dashboard 与英文 `README.md` 显著标注；`.env.example` 与 `src/agent/llm_client.py` 已原生预留 `JUDGE_API_KEY / JUDGE_BASE_URL / JUDGE_MODEL`，W08–W10 扩展多模型横评时零改码切换跨家族裁判。
  - **严守学术诚信（绝不伪造人工评分）**：`notebooks/18` Cell 8 已分层盲抽 10 例（隐藏消融臂身份，编号 `BLIND-01`–`BLIND-10`）生成匿名审阅手册 `output/eval/v0.1_human_calibration_10cases.md` 与空白打分模板 `output/eval/v0.1_human_calibration_template.csv`；本人后续完成 15 分钟盲评并另存为 `v0.1_human_calibration_filled.csv` 后，重跑 Cell 8 即可自动计算 Pearson $r$、Spearman $\rho$ 与 Quadratic Weighted $\kappa$。

---

## 四、`v0.5.0` 容器化与全仓测试验收记录

| 验收项 | 执行命令 / 环境 | 实测结果 |
| :--- | :--- | :--- |
| **轻量分层镜像构建** | `docker build -t endosafe-agent:v0.5 .`（OrbStack `2.2.5` / Docker `29.8.2` / Apple Silicon `arm64`） | 构建上下文 `11.73 MB`；**镜像压缩内容 `328 MB`**（展开 `1.46 GB`，剔除 `[bio]` 单细胞栈瘦身约 5×） |
| **镜像密钥防泄露核验** | `docker run --rm endosafe-agent:v0.5 ls -la /app` | `/app/.env`、`/app/data/*`、`/app/output/*` 均严格不存在；`.dockerignore` 100% 拦截生效 |
| **无 `.env` 容器全量测试** | `docker run --rm -v "$(pwd)/data:/app/data" endosafe-agent:v0.5 pytest -q` | **`119 passed in 9.32s`**（与本机 `.venv` **`119 passed in 5.94s`** 100% 一致） |
| **Compose 端到端健康与双入口验收** | `docker compose up -d` + `curl /_stcore/health` + 容器内 `endosafe audit` + Streamlit `AppTest` | `8501` 健康检查 `200 ok`；`endosafe audit --entity PROK1 --type target` 输出 `PASS` / `siRNA_ASO_targeted_delivery` / 0 假引用；Web `fenoprofen` (`RED_LINE_BLOCK`) 与 `PROK1` (`PASS`) 导出 >500 字符 Markdown 均通过 |

---

## 五、诚实能力边界与 W06–W08 `v1.0` 升级路线（Zero-Leakage 误差分析）

`endosafe_full` 的全部 9 个残余误差高度集中在仅有的 **5 个案例** 且指向 **2 个清晰的系统级演进方向**（严守 Zero-Leakage，未对任何个案写死补丁）：

1. **边界一：`E4_Over_Conservative_GoF_Edge`（3 例，并级联导致 3 例 `E5`）**：
   - `EB-08 infliximab` & `EB-09 etanercept`：Open Targets MGI 将 `TNF` 的 `MP:0011091` 标为胚胎致死，实为 3'-UTR 敲除导致的 **TNF 过表达（Gain-of-Function）模型 `Tnf<em5Boui>`（`PMID:33210082`）**，与抗 TNF 拮抗方向相反；
   - `EB-17 pentoxifylline`：老药说明书采用 pre-PLLR 章节标题，正则触发 `FDA_HIGH_RISK` 偏保守；
   - **W07 升级方案（FS3 v1.0）**：解析 MGI `biologicalModels` 等位基因符号/类型区分 **LoF（null/knockout）vs GoF（overexpression/knock-in）** 方向性，并细化 pre-PLLR 说明书否定语境过滤。
2. **边界二：`E2_Clinical_Failure_Miss`（3 例：`EB-07 raloxifene`、`EB-08 infliximab`、`EB-10 rofecoxib`）**：
   - **“严格接地字面主义（Grounded Literalism）”现象**：ClinicalTrials.gov API v2 对 `NCT00001848`（raloxifene，因加速疼痛复发而失败）与 `NCT00604864`（infliximab，深部内异症阴性 RCT）均仅标注 `overallStatus="COMPLETED"` 且 `whyStopped=null`；同时 `chembl.py` 尚未提取 `withdrawn_flag`（rofecoxib 2004 年心血管撤市）。在严格“只依据工具返回证据”的护栏下，Agent 不敢凭先验记忆妄断试验失败或撤市；
   - **W07–W08 升级方案**：在 `chembl.py` 增加 `withdrawn_flag` / `withdrawn_reason` 字段抓取，并在 `node_clinical_history` 对 `COMPLETED` 内异症试验补查关联结果发表文献（PubMed `NCT` 交叉检索），从工具层补齐“已完成但阴性 RCT”的一手证据！
3. **单隔室边界（直通 W06 Phase A）**：`v0.5.0` 的单细胞表达反转与 WOI 保护基线来自 HECA 在位子宫内膜（eutopic），尚未纳入**配对异位病灶（ectopic lesions）**与**正常人卵巢皮质（ovarian cortex）**——W06 起即在 Colab 51G 接入 `Tan 2022 (GSE179640)` 与 `Fonseca 2023 (GSE213216)`，正式迈向双隔室保生育靶点建模（`v1.0` → `v1.5`）。
