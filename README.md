# endo-learning

内异症（Endometriosis）单细胞 + AI 课题（`EndoSafe-Agent`）的**编程学习、生信计算与可信 Agent 工程仓库**。  
配套计划：Obsidian `科研项目/博士课题-创新方向探索/周执行计划.md`、`[[博士职业发展与学习规划（2026-2030）]]`、`[[EndoSafe-Agent课题设计与论文蓝图]]`。

当前里程碑：**`EndoSafe-Agent v0.4` 已收官（第 1–4 周全部达成，全仓 70/70 `pytest` 全绿）**——已打通 HECA 全量去混杂与供体级分析、纯 Python 药物重定位（FS3 v0.2）、5 大权威生物数据库 MCP-ready 客户端、**12 工具 `FastMCP` 标准服务器**、**`LangGraph` 4 步确定性安全审计状态机**、**3 层程序级引用真伪硬核验（0 假引用）**及 **`Audit`/`Discovery` 双入口 CLI**；下周（第 5 周）进入 24 项 `EndoDrug-Bench` 3 层 Eval Harness、`Dockerfile` 与 Web Demo 冲刺（`v0.5`）。

---

## 双端运行环境与分工规范

| 运行端 | 计算资源 / 内核 | 数据存储路径 | 适用任务 |
|---|---|---|---|
| **本地 Mac** | `.venv`（`Python 3.11.18`，16 GB 内存） | 本机 `endo-learning/data/`（仅存小数据与冻结快照，**不入 Git**） | 写模块化 `src/` 代码、跑 `mini_heca_10k.h5ad`（1 万细胞）、LINCS 重定位、5 库快照、`FastMCP`/`LangGraph` Agent、CLI 与 `pytest` 测试 |
| **Google Colab Pro** | **51 GB High-RAM**（CPU 运行时，用完即断） | **5 TB Google Drive**：`/content/drive/MyDrive/endo-learning/{data,outputs,checkpoints}` | 存完整 HECA（`16.01 GB`，313,527 细胞）与后续异位病灶单细胞图谱、跑全量去混杂与整合分析 |

### 1. 本地环境安装与凭据配置（`uv` + `.env`）

```bash
cd endo-learning
uv venv --python 3.11
source .venv/bin/activate

# 生信与统计核心依赖（第 1–3 周）
uv pip install jupyter ipykernel pandas numpy matplotlib seaborn \
               scanpy anndata leidenalg requests pydeseq2 gseapy liana pytest

# Agent / MCP / LangGraph 工程依赖（第 4 周）
uv pip install openai pydantic python-dotenv mcp fastmcp langgraph langchain-openai
```

配置模型无关 LLM 凭据（支持 DeepSeek 官方、TokenRhythm 基元律动或其他 OpenAI 兼容网关，仅改 `.env` 零改码）：

```bash
cp .env.example .env
# 在 .env 中填入真实 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL（.env 已被 .gitignore 严格拦截）
git check-ignore -v .env
```

日常打开 IDE 后，在 Notebook 右上角选择 **`.venv (Python 3.11.18)`** 内核；运行全仓自动化测试（**70 项断言全绿，含真实 `FastMCP` stdio 子进程协议测试**）：

```bash
.venv/bin/python -m pytest -v
```

### 2. `EndoSafe-Agent` 双入口 CLI 快速演示

```bash
# 入口一：Audit Mode（单药或单靶点深度安全尽调，支持 --type auto|drug|target 与 --use-mcp）
.venv/bin/python -m src.cli audit --entity fenoprofen --type drug
.venv/bin/python -m src.cli audit --entity PROK1 --type target

# 入口二：Discovery Mode（按 LINCS 表达反转 + WOI 惩罚批量筛选并逐药审计）
.venv/bin/python -m src.cli discover --top-n 3 --exclude-woi-core

# 启动标准 MCP Server（stdio 协议，供 Claude Desktop / Cursor / 外部 Agent 接入）
.venv/bin/python -m src.mcp_server.server
```

### 3. Colab ↔ 本地双向协作流

- **代码自动切换路径**：需要上 Colab 的 Notebook 顶部统一使用 `IN_COLAB = os.path.exists("/content")` 自动识别运行环境并指向 `Google Drive` 或本地目录。
- **涉及 `drive.mount("/content/drive")` 时去 Colab 网页端运行**：IDE 插件暂不支持网盘 OAuth 弹窗。
- **Colab 回传 Git 标准流（已固化进 [AGENTS.md](AGENTS.md)）**：跑完后下载 `.ipynb` 到 `~/Downloads/`，向 Agent 发送 **「下好了」** / **「同步 Colab」**，自动校对输出、覆盖归档并 `commit & push`。
- **算力成本卫生**：Colab 跑完及时执行 `Runtime → Disconnect and delete runtime`。

---

## 目录结构

```text
endo-learning/
├── AGENTS.md        # 项目级 Agent 自动协作规则（「下好了」一键同步、逐行中文注释约定等）
├── .env.example     # 模型无关 LLM 配置模板（真实 .env 永不入 Git）
├── data/            # 数据与冻结快照目录（.gitignore 拦截，绝不入 Git）
│   ├── raw/         #   只读原始测试数据（如 pbmc3k）
│   ├── cache/       #   API 带时间戳冻结快照（SnapshotClient 自动读写）与 LINCS GMT 快照
│   └── processed/   #   本机小样本、全量分泌期 DEG、WOI 基线、LIANA+、LINCS 候选表与五库证据档案
├── notebooks/       # 第 1–4 周学习与实战 Notebook（00–17）
├── src/             # 可复用生信、MCP 与 Agent 工程模块
│   ├── paths.py                 # 统一路径管理
│   ├── heca_preprocess.py       # 模块 A：HECA 去混杂过滤与供体层混杂体检
│   ├── heca_query.py            # HECA DEG/WOI/LIANA+ 与 LINCS 5,425 化合物内存高速查询引擎
│   ├── drug_repurposing.py      # 纯 Python KS/方向反转打分 + Tier 2 WOI 着床窗惩罚
│   ├── evidence_aggregator.py   # 五库合流聚合引擎 + FS3 v0.2 生殖安全评级 + 创新点 4 模态分流 + 引用白名单
│   ├── cli.py                   # 双入口命令行（python -m src.cli audit / discover）
│   ├── clients/                 # 5 大权威生物数据库 MCP-ready 客户端包
│   │   ├── http_utils.py        #   SnapshotClient（超时、429/5xx 退避重试、限流、带 fetched_at 快照缓存）
│   │   ├── opentargets.py       #   Open Targets GraphQL v4（疾病关联、4 赛道成药性、安全警示、MGI 小鼠表型）
│   │   ├── chembl.py            #   ChEMBL REST v3（去盐标准化、母核↔盐型机制回退、人源单蛋白 pChEMBL）
│   │   ├── fda_label.py         #   openFDA Drug Labeling（官方妊娠/致畸/黑框原文、防套话红线分级、set_id 溯源）
│   │   ├── pubmed.py            #   NCBI PubMed E-utilities（限速、内异症 + 生殖安全双路文献与真实 PMID）
│   │   └── clinicaltrials.py    #   ClinicalTrials.gov API v2（试验状态、why_stopped、妊娠排除扫描）
│   ├── mcp_server/              # 标准开源 MCP 协议层（EndoSafe-MCP）
│   │   ├── server.py            #   FastMCP("EndoSafe-MCP") 注册 12 个无冗余工具（stderr 日志防管道污染）
│   │   └── client_bridge.py     #   官方 mcp SDK stdio 子进程客户端桥接器（兼容 Jupyter 与同步调用）
│   └── agent/                   # 可信确定性安全审计 Agent 核心包
│       ├── schemas.py           #   Pydantic v2 强类型契约（AuditReport / CitationWhitelist / ToolTraceEntry / LLMUsageStats）
│       ├── llm_client.py        #   模型无关 OpenAI 兼容客户端（dotenv_values 隔离、Token/费用埋点、结构化 1x 自修复）
│       ├── state.py             #   LangGraph AuditState 契约（确定性事实与 LLM 文案物理分离）
│       ├── graph.py             #   4 步不可跳过确定性审计状态机 + 引用自愈回环 + use_mcp 协议切换
│       ├── citation_guardrail.py#   3 层程序级引用真伪硬核验（结构化 + 全正文正则扫雷 + 等级防篡改 + sanitize 兜底）
│       └── runner.py            #   Audit Mode & Discovery Mode 主调度器（Markdown 尽调卡片 + JSON Trace 落盘）
├── tests/           # pytest 自动化回归测试套件（70 项断言全绿）
├── notes/           # 论文精读、周阶段总结、EndoDrug-Bench 种子表与顶刊模板笔记
├── figs/            # 正式科研图件（Marker、Pseudobulk、GSEA、LIANA、LINCS/WOI、五库全景图、裸模型 vs Agent 预演图）
├── output/          # 临时运行产物与报告输出（.gitignore 拦截，不入 Git）
├── .gitignore
└── README.md
```

---

## `EndoSafe-MCP` 12 个标准工具清单（`src/mcp_server/server.py`）

| 分组 | 工具名称 | 底层模块 | 核心能力 |
| :--- | :--- | :--- | :--- |
| **单细胞与重定位（3）** | `query_heca_gene_profile` | `src/heca_query.py` | 聚合查询 4 亚群分泌期 DEG、822 基因 WOI 基线与 LIANA+ 异常通讯轴 |
| | `get_top_lincs_candidates` | `src/heca_query.py` | 按 `adjusted_rank` 输出 LINCS Top 候选清单（支持剔除 WOI 核心命中） |
| | `lookup_lincs_drug` | `src/heca_query.py` | 大小写不敏感检索指定药物的 LINCS 反转得分与 WOI 命中明细 |
| **5 大权威生物库（7）** | `get_target_profile` | `src/clients/opentargets.py` | Open Targets 靶点画像、4 赛道成药性、安全警示与 MGI 小鼠表型（360 KB→3 KB 压缩） |
| | `resolve_molecule` | `src/clients/chembl.py` | 药物去盐标准化解析为 ChEMBL ID、`max_phase` 与黑框状态 |
| | `get_drug_mechanisms` | `src/clients/chembl.py` | 人源靶点机制与母核↔盐型家族回退查询 |
| | `get_fda_repro_safety` | `src/clients/fda_label.py` | openFDA 妊娠/黑框/禁忌原文解析、PLLR 防套话分级与 `set_id` 溯源 |
| | `search_endo_literature` | `src/clients/pubmed.py` | NCBI PubMed 内异症机制与治疗文献检索（真实 PMID） |
| | `search_repro_safety_literature` | `src/clients/pubmed.py` | NCBI PubMed 生殖/胚胎/着床毒理独立反证检索（真实 PMID） |
| | `search_trials` | `src/clients/clinicaltrials.py` | ClinicalTrials.gov v2 试验状态、`why_stopped` 与妊娠排除扫描 |
| **FS3 聚合审计（2）** | `audit_drug_candidate` | `src/evidence_aggregator.py` | 药物级五库合流审计、FS3 v0.2 定级、创新点 4 模态分流与引用白名单 |
| | `audit_target_candidate` | `src/evidence_aggregator.py` | 靶点级四库合流审计、WOI 保护护栏与 `siRNA/ASO` 靶向递送分流 |

---

## Notebook、模块与笔记索引

### 第 1 周：环境搭建、Python/Scanpy 起步与双端闭环 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `notebooks/00_env_check.ipynb` | 本机环境自检（解释器、核心库、目录、Scanpy 冒烟） | 本地 `.venv` | ✅ 6/6 PASS |
| `notebooks/01_python_basics.ipynb` | 零基础 Python 核心语法与内异症基因逻辑练习 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/02_pandas_plotting.ipynb` | Excel 思维上手 `pandas` 表格与 `seaborn` 统计图 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/03_scanpy_quickstart.ipynb` | `AnnData` 结构与 `pbmc3k` 标准单细胞全流程 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/04_colab_setup_check.ipynb` | Colab 51G 三件套、Drive 防丢演练、下载完整 HECA & `backed="r"` 摸底 | Colab 网页端 | ✅ 已完成 |
| `notebooks/05_make_mini_heca.ipynb` | 按 `Group × Binary Stage` 分层抽 1 万细胞回本机并出 UMAP 图 | 云端抽样 + 本地出图 | ✅ 已完成 |
| `notebooks/06_api_warmup.ipynb` | Open Targets GraphQL + PubMed API 初探查询 `PGR` | 本地 `.venv` | ✅ 已完成 |
| `notes/heca_reading_notes.md` | HECA 主论文精读 4 问、官方仓库代码入口与 313,527 细胞实测轮廓 | Markdown 笔记 | ✅ 已完成 |

### 第 2 周：HECA 去混杂、供体级 DEG、通路富集与细胞间通讯 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `src/heca_preprocess.py` | 模块 A 去混杂过滤（`main` / 纯 `C` vs `E` 敏感性口径）与供体层混杂体检可复用模块 | 本地 + Colab 通用 | ✅ 已完成 |
| `notebooks/07_heca_markers_and_qc.ipynb` | HECA Fig. 2–3 核心谱系/周期 Marker 验真与模块 A 去混杂清洗（`figs/heca_mini_markers_dotplot.png`） | 本地 `.venv` | ✅ 已完成 |
| `notebooks/08_pseudobulk_deg_prototype.ipynb` | 供体级 Pseudobulk + `PyDESeq2`（`~ dataset + Group`）本地小样本原型与共线性体检 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/08_pseudobulk_deg_full.ipynb` | 全量自然分泌期 4 亚群供体级 DEG、论文 `DKK1/GREB1/IGF1/IGF2` 验真与纯 `C` vs `E` 敏感性分析（2 张图 + 4 份全量 DEG） | Colab 51G | ✅ 已完成 |
| `notebooks/09_pathway_and_woi_baseline.ipynb` | 全量分泌期 DEG Pre-ranked GSEA/ORA 通路富集（`figs/heca_secretory_pathways.png`）与着床窗保护红线 `woi_protective_genes.csv` | 本地 `.venv` | ✅ 已完成 |
| `notebooks/10_cell_communication_liana.ipynb` | 双端自适应 `LIANA+` 细胞通讯分析：全量 72,843 细胞分泌期基质–上皮–髓系 Ctrl vs Endo 对比（`figs/heca_secretory_ccc_dotplot.png`） | 本地练手 + Colab 51G | ✅ 已完成 |
| `notes/heca_reproduction_summary.md` | 串联本周核心图的 1 页结构化 HECA 复现总结、纯 `C` vs `E` 稳健信号与着床窗避坑红线 | Markdown 笔记 | ✅ 已完成 |
| `notes/ectopic_datasets_scout.md` | UCSF Sirota 药物重定位仓库接口与 `Tan 2022 (GSE179640)` / `Fonseca 2023 (GSE213216)` 异位病灶数据集踩点 | Markdown 笔记 | ✅ 已完成 |

### 第 3 周：药物重定位（FS3 v0.2）、5 大权威客户端与五库合流证据引擎 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `src/drug_repurposing.py` | 去噪分泌期疾病特征构建、纯 Python KS/方向反转打分、LINCS L1000 共识接入与 Tier 2 WOI 惩罚重排 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/11_disease_signature_and_reversal.ipynb` | 去噪特征集导出、纯 Python 反转打分验算、LINCS 5,425 化合物重排与对比图（`figs/lincs_reversal_vs_woi_penalty.png`） | 本地 `.venv` | ✅ 已完成 |
| `src/clients/{http_utils,opentargets,chembl,fda_label,pubmed,clinicaltrials}.py` | 统一冻结快照底座（`SnapshotClient`）+ 5 大权威生物医药/生殖安全 MCP-ready 客户端 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/12_bio_clients_dev.ipynb` | Part I（Open Targets + MGI 小鼠表型红线）+ Part II（ChEMBL/openFDA/PubMed/ClinicalTrials 联合压测与严格 JSON 验收） | 本地 `.venv` | ✅ 已完成 |
| `src/evidence_aggregator.py` | 五库合流引擎（`audit_drug_candidate` / `build_candidate_dossier` / `audit_target_candidate`）+ **FS3 v0.2** + **创新点 4 模态分流** + 引用白名单 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/13_candidate_evidence_dossier.ipynb` | 20 药（14 LINCS 临床 Top + 6 定标对照）+ 4 标杆靶点端到端审计、导出 CSV/JSON 与全景图（`figs/week3_candidate_dossier_overview.png`） | 本地 `.venv` | ✅ 已完成 |
| `tests/test_clients_and_repurposing.py` (+ `test_block_b.py` / `test_clients_friday.py` / `test_aggregator.py`) | 第 3 周离线自动化回归测试套件（31 项断言全绿） | 本地 `.venv` | ✅ 31/31 PASS |
| `notes/week3_repurposing_and_clients_summary.md` | 第 3 周技术报告：FS3 v0.2 拦截发现、5 大 API 踩坑与快照设计、靶点级审测对论文 1 的支撑 | Markdown 笔记 | ✅ 已完成 |
| `notes/endodrug_bench_v01_seed.md` | `EndoDrug-Bench` v0.1 四类分层种子清单（24 项药物与靶点，含显性/隐性生殖风险锚点） | Markdown 笔记 | ✅ 已完成 |
| `notes/agent_benchmark_templates.md` | 顶刊模板精读：Ferber (*Nature Cancer* 2025)、OriGene 与 TxAgent (`arXiv:2503.10970`) 三大标杆架构映射 | Markdown 笔记 | ✅ 已完成 |

### 第 4 周：Agent 工程化、12 工具 `FastMCP`、`LangGraph` 状态机与零幻觉引用护栏 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `src/agent/{schemas,llm_client}.py` + `.env.example` | `Pydantic v2` 强类型审计契约与模型无关 OpenAI 兼容客户端（`dotenv_values` 隔离、Token/费用埋点、1× 校验自修复） | 本地 `.venv` | ✅ 已完成 |
| `notebooks/14_llm_pydantic_and_native_tool_loop.ipynb` | DeepSeek 结构化校验实测 + 手写 ~50 行原生 `while tool_calls:` 循环 + `Brequinar`/`raloxifene` 裸答对比 | 本地 `.venv` | ✅ 已完成 |
| `src/heca_query.py` + `src/mcp_server/{server,client_bridge}.py` | HECA/LINCS 高速内存查询引擎 + 12 工具 `FastMCP("EndoSafe-MCP")` 服务器 + 官方 MCP `stdio` 子进程桥接器 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/15_fastmcp_server_and_client.ipynb` | `FastMCP` 子进程 `list_tools()` 12/12 校验与 4 项真实协议调用（与直调 100% 一致，0 Token） | 本地 `.venv` | ✅ 已完成 |
| `src/agent/{state,graph,citation_guardrail,runner}.py` | `LangGraph` 4 步不可跳过审计状态机 + 3 层程序级引用真伪硬核验（自愈回环 + `sanitize_report`）+ `Audit`/`Discovery` 双入口调度器 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/16_langgraph_audit_pipeline.ipynb` | `fenoprofen`/`Tranilast`/`PROK1` 4 步状态机实测、Mermaid 拓扑图 + 投毒报告 6/6 违规拦截与清洗归零压测 | 本地 `.venv` | ✅ 已完成 |
| `src/cli.py` | `argparse` 双入口命令行工具（`audit` / `discover`，支持 `--use-mcp`、红绿灯摘要与核验印章输出） | 本地 `.venv` | ✅ 已完成 |
| `notebooks/17_agent_vs_bare_llm_preview.ipynb` | 9 项 `EndoDrug-Bench` 种子「裸 DeepSeek vs EndoSafe-Agent」定量预演 + NCBI/CT.gov 实时验真 + 3 联图（`figs/week4_bare_vs_agent_preview.png`） | 本地 `.venv` | ✅ 已完成 |
| `tests/test_agent_foundation.py` + `test_heca_and_mcp.py` + `test_langgraph_pipeline.py` + `test_guardrail_and_runner.py` + `test_mcp_and_agent.py` | 第 4 周完整离线 Mock + 真实 MCP `stdio` 自动化测试套件（39 项新增断言，**全仓累计 70/70 PASS**） | 本地 `.venv` | ✅ 70/70 PASS |
| `notes/week4_mcp_and_agent_summary.md` | 第 4 周技术总结：4 阶架构演进、工程踩坑、`infliximab` MGI GoF 科学发现与 3 个论文 Fig. 4d 裸模型翻车实录 | Markdown 笔记 | ✅ 已完成 |

---

## 工作约定

1. **严禁大数据与凭据入库**：`.gitignore` 屏蔽 `data/`、`data/cache/`、`*.h5ad`、`*.csv`、`output/`、`.venv/`、`.env`（保留 `.env.example`）。每次提交前必须执行 `git check-ignore -v .env`、`git status` 与 `git log --stat` 复核。
2. **MCP 零重构与 Zero-Leakage 规范**：工具函数统一使用基础类型参数、纯 Python JSON 返回值（零 `NaN`）；Agent System Prompt 与确定性规则严禁写死任何 `EndoDrug-Bench` 药物/靶点个案特判。
3. **重计算在云端、工程在本地**：全量 HECA（`16.01 GB`）永久存 Google Drive `/content/drive/MyDrive/endo-learning/data/raw/endometriumAtlasV2_cells_with_counts.h5ad`，本机运行 `mini_heca_10k.h5ad`、LINCS 重定位、5 库快照与可信 Agent 工程。

---

## 参考资源

- **HECA 主论文**：Marečková et al., *Nature Genetics* 56, 1925–1937 (2024)
- **HECA 官方代码库**：<https://github.com/ventolab/Human-Endometrial-Cell-Atlas_HECA>
- **UCSF Sirota Lab 药物重定位参考仓库**：<https://github.com/dtm2451/EndometriosisDrugRepurposing>
- **对标可信生物医药 Agent 模板**：Ferber et al. (*Nature Cancer* 2025)、OriGene (2025)、TxAgent (`arXiv:2503.10970`, Gao/Zitnik et al. 2025)
- **Model Context Protocol / FastMCP & LangGraph**：<https://modelcontextprotocol.io/> · <https://langchain-ai.github.io/langgraph/>
- **权威数据源 API**：Open Targets (<https://platform.opentargets.org/>) · ChEMBL v3 (<https://www.ebi.ac.uk/chembl/api/data/docs>) · openFDA (<https://open.fda.gov/apis/drug/label/>) · ClinicalTrials.gov v2 (<https://clinicaltrials.gov/data-api/api>)

---

_首次建立：2026-12-01 ｜ 第 1 周收口：2026-12-08 ｜ 第 2 周收口：2026-12-14 ｜ 第 3 周收口：2026-12-22 ｜ 第 4 周收口（v0.4）：2026-12-27_
