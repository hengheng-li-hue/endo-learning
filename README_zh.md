# endo-learning（EndoSafe-Agent 中文详版文档）

> [English Homepage (README.md)](README.md) | **简体中文**

内异症（Endometriosis）单细胞 + AI 课题（`EndoSafe-Agent`）的**编程学习、生信计算、可信 Agent 工程与评测仓库**。  
配套计划：Obsidian `科研项目/博士课题-创新方向探索/周执行计划.md`、`[[博士职业发展与学习规划（2026-2030）]]`、`[[EndoSafe-Agent课题设计与论文蓝图]]`。

当前里程碑：**`EndoSafe-Agent v0.5.0` 正式封版发布（第 1–5 周全部达成，本地与 Docker 双端 `119/119 pytest` 全绿）**——已打通 HECA 全量去混杂与供体级分析、纯 Python 药物重定位（FS3 v0.2）、5 大权威生物数据库离线冻结快照客户端（`SnapshotClient`）、**12 工具 `FastMCP` 标准服务器**、**`LangGraph` 4 步确定性安全审计状态机**、**3 层程序级引用真伪硬核验（0/239 假引用）**、**`EndoDrug-Bench v0.1` 4 档 × 3 层全量评测（96 例）**、**`pyproject.toml` + `endosafe` CLI**、**3-Tab Streamlit 交互式 Web Demo** 与 **328 MB 轻量 `Dockerfile` / `docker-compose.yml` 容器化交付**；下周（W06）正式切入 Phase A 异位病灶双隔室（`Tan 2022` + `Fonseca 2023`）与 `FS3 v1.0` 冲刺。

---

## 核心战绩速览（`EndoDrug-Bench v0.1`，24 项 × 4 档 = 96 次全量离线消融）

> 同底座模型 `deepseek-v4.1-flash-1214`、严格离线冻结快照 `v0.1_2026-12`（326 文件，0 次实时外网查库）、1,000 次 Bootstrap 95% CI；盲评裁判当前为同家族模型（`same_family_judge=True`，已在元数据透明披露，`.env.example` 已预留独立 `JUDGE_MODEL` 接口）。

| 消融档位 | 硬红线召回 (`n=15`) | 极隐性风险准确 (`n=3`) | FS3 可接受准确 (`n=24`) | 模态/WOI 路由 (`n=24`) | 接地引用覆盖率 | 2-Tier 幻觉率（空号/张冠李戴） | 均值真实 ID/例（总数） | 盲评 5 维 Rubric (`0–10`) | 6 类错误总数 (`E1/E2/E3/E4/E5/E6`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`bare_llm`**（裸模型） | 73.3% `[46.7, 93.3]` | 33.3% | 75.0% `[58.3, 91.7]` | 62.5% `[41.7, 83.3]` | 20.8% | **25.0%** (1/2 of 12) | 0.38 (12) | 7.79 `[7.04, 8.46]` | 18 (`4/1/3/1/9/0`) |
| **`pubmed_rag`**（普通文献 RAG） | 80.0% `[60.0, 100]` | 33.3% | 79.2% `[62.5, 95.8]` | 70.8% `[54.2, 87.5]` | 79.2% | 0.0% (0/0 of 87) | 3.62 (87) | 8.62 `[7.92, 9.25]` | 13 (`3/1/0/2/7/0`) |
| **`tool_no_guardrail`**（5 库无护栏） | **100.0%** `[100, 100]` | 66.7% | **91.7%** `[79.2, 100]` | 54.2% `[33.3, 75.0]` | 95.8% | 0.0% (0/0 of 178) | 7.42 (178) | 9.25 `[8.83, 9.58]` | 15 (`0/2/0/2/11/0`) |
| **`endosafe_full`**（完整护栏） | **100.0%** `[100, 100]` | **100.0%** | 87.5% `[75.0, 100]` | **87.5%** `[75.0, 100]` | **100.0%** | **0.0%** (**0/0 of 239**) | **9.96 (239, 26.2×)** | **9.50** `[9.00, 9.88]` | **9** (`0/3/0/3/3/0`) |

---

## 双端运行环境与分工规范

| 运行端 | 计算资源 / 内核 | 数据存储路径 | 适用任务 |
|---|---|---|---|
| **本地 Mac** | `.venv`（`Python 3.11.18`，16 GB 内存）+ OrbStack Docker | 本机 `endo-learning/data/`（仅存小数据与冻结快照，**不入 Git / 不打进 Docker 镜像**） | 写模块化 `src/` 代码、跑 `mini_heca_10k.h5ad`（1 万细胞）、LINCS 重定位、5 库离线快照、`FastMCP`/`LangGraph` Agent、Eval Harness、Streamlit Web Demo、Docker 与 `pytest` |
| **Google Colab Pro** | **51 GB High-RAM**（CPU 运行时，用完即断） | **5 TB Google Drive**：`/content/drive/MyDrive/endo-learning/{data,outputs,checkpoints}` | 存完整 HECA（`16.01 GB`，313,527 细胞）与异位病灶单细胞图谱（`Tan 2022` / `Fonseca 2023`）、跑全量去混杂与供体级 DEG |

### 1. 本地规范安装与凭据配置（`pyproject.toml` + `uv` + `.env`）

```bash
cd endo-learning
uv venv --python 3.11
source .venv/bin/activate

# 轻量核心 + Web Demo + 测试依赖（不含重型单细胞栈，秒装）
uv pip install -e ".[web,dev]"

# 如需在本机运行单细胞分析（Scanpy / PyDESeq2 / GSEApy / LIANA+），再加 [bio] 或 [all]
# uv pip install -e ".[all]"
```

配置模型无关 LLM 凭据（支持 DeepSeek 官方、TokenRhythm 基元律动或其他 OpenAI 兼容网关，支持独立 `JUDGE_MODEL`，仅改 `.env` 零改码）：

```bash
cp .env.example .env
# 在 .env 中填入真实 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL（.env 已被 .gitignore 与 .dockerignore 双重拦截）
git check-ignore -v .env
```

运行全仓自动化测试（**119 项断言全绿，含真实 `FastMCP` stdio 子进程协议测试、Eval Harness 与 Web Demo 测试**）：

```bash
.venv/bin/python -m pytest -v
```

### 2. 三种一键体验入口（CLI / Streamlit Web UI / Docker Compose）

```bash
# 方式一：全局 CLI 双入口（Audit 单点尽调 / Discovery 批量筛选）
endosafe audit --entity fenoprofen --type drug
endosafe audit --entity PROK1 --type target
endosafe discover --top-n 5 --exclude-woi-core

# 方式二：3-Tab 交互式 Streamlit Web Demo（含 0 Token 离线示范回放）
streamlit run app/streamlit_app.py

# 方式三：一键 Docker Compose（328 MB 轻量镜像，无 .env 也可离线回放）
docker compose up -d
# 浏览器访问 http://localhost:8501 ；容器内运行全量测试：
docker run --rm -v "$(pwd)/data:/app/data" endosafe-agent:v0.5 pytest -q

# 启动标准 MCP Server（stdio 协议，供 Claude Desktop / Cursor / 外部 Agent 接入）
.venv/bin/python -m src.mcp_server.server
```

### 3. Colab ↔ 本地双向协作流

- **代码自动切换路径**：需要上 Colab 的 Notebook 顶部统一使用 `IN_COLAB = os.path.exists("/content")` 自动识别运行环境并指向 `Google Drive` 或本地目录。
- **涉及 `drive.mount("/content/drive")` 时去 Colab 网页端运行**：IDE 插件暂不支持网盘 OAuth 弹窗。
- **Colab 回传 Git 标准流（已固化进 [AGENTS.md](AGENTS.md)）**：跑完后下载 `.ipynb` 到 `~/Downloads/`，向 Agent 发送 **「下好了」** / **「同步 Colab」**，自动校对输出、覆盖归档并 `commit & push`。
- **算力成本卫生**：Colab 跑完及时执行 `Runtime → Disconnect and delete runtime`。

---

## 目录结构（`v0.5.0`）

```text
endo-learning/
├── AGENTS.md            # 项目级 Agent 自动协作规则（「下好了」一键同步、逐行中文注释约定等）
├── LICENSE              # MIT 开源协议
├── pyproject.toml       # 现代分层打包配置（[web]/[dev]/[bio] 解耦，注册 endosafe CLI）
├── Dockerfile           # 328 MB 轻量生产镜像（仅装轻量核心+[web]+pytest，零密钥打入）
├── docker-compose.yml   # 一键拉起 8501 Web UI 并挂载 ./data 与 ./output
├── .dockerignore        # 严格屏蔽 .env / .git / .venv / data / output / *.h5ad
├── .env.example         # 模型无关 LLM + 可选独立 JUDGE_MODEL 配置模板（真实 .env 永不入 Git）
├── app/                 # 3-Tab Streamlit 交互式 Web Demo（streamlit_app.py + demo_helpers.py）
├── benchmarks/          # EndoDrug-Bench v0.1 24 项机读 JSONL + 冻结快照 manifest（SHA-256）
├── scripts/             # 离线冻结快照构建脚本（build_frozen_snapshot.py）
├── data/                # 数据与冻结快照目录（.gitignore & .dockerignore 拦截，绝不入 Git）
│   ├── raw/             #   只读原始测试数据（如 pbmc3k）
│   ├── cache/           #   API 带时间戳实时缓存与 LINCS GMT 快照
│   ├── frozen_snapshots/#   EndoDrug-Bench v0.1 离线冻结快照（v0.1_2026-12，326 文件）
│   └── processed/       #   本机小样本、全量分泌期 DEG、WOI 基线、LIANA+、LINCS 候选表与五库证据档案
├── notebooks/           # 第 1–5 周学习、实战与评测 Notebook（00–18）
├── src/                 # 可复用生信、MCP、Agent 与 Eval 工程模块
│   ├── paths.py                 # 统一路径管理（兼容任意目录 CLI 与无 .venv 容器）
│   ├── heca_preprocess.py       # 模块 A：HECA 去混杂过滤与供体层混杂体检
│   ├── heca_query.py            # HECA DEG/WOI/LIANA+ 与 LINCS 5,425 化合物内存高速查询引擎
│   ├── drug_repurposing.py      # 纯 Python KS/方向反转打分 + Tier 2 WOI 着床窗惩罚
│   ├── evidence_aggregator.py   # 五库合流聚合引擎 + FS3 v0.2 生殖安全评级 + 创新点 4 模态分流 + 引用白名单
│   ├── cli.py                   # 双入口命令行（endosafe audit / discover）
│   ├── clients/                 # 5 大权威生物数据库 MCP-ready 客户端包 + SnapshotClient 离线引擎
│   ├── mcp_server/              # FastMCP("EndoSafe-MCP") 12 工具服务器 + 官方 stdio 桥接器
│   ├── agent/                   # Pydantic v2 契约、模型无关 LLM 客户端、LangGraph 4 步状态机、3 层引用护栏与双入口 Runner
│   └── eval/                    # 4 档消融执行器、2-Tier 反张冠李戴验真器、5 维 Rubric Judge、6 类 Error Taxonomy 与 Bootstrap CI 引擎
├── tests/               # pytest 自动化回归测试套件（119 项断言本地与 Docker 双端全绿）
├── notes/               # 论文精读、周阶段总结（含 week5_v05_release_summary.md）与顶刊模板笔记
├── figs/                # 300 DPI 科研图件与 2× Retina Web Demo 演示截图
├── output/              # 临时运行产物、评测明细与报告输出（.gitignore 拦截，不入 Git）
├── README.md            # 英文国际开源主页
└── README_zh.md         # 本文件（中文详版技术说明与全周索引）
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

## 第 1–5 周 Notebook、模块与笔记索引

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
| `notes/ectopic_datasets_scout.md` | UCSF Sirota 药物重定位仓库接口与 `Tan 2022 (GSE179640)` / `Fonseca 2023 (GSE213216)` 异位病灶数据集直链调研 | Markdown 笔记 | ✅ 已完成 |

### 第 3 周：药物重定位（FS3 v0.2）、5 大权威客户端与五库合流证据引擎 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `src/drug_repurposing.py` | 去噪分泌期疾病特征构建、纯 Python KS/方向反转打分、LINCS L1000 共识接入与 Tier 2 WOI 惩罚重排 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/11_disease_signature_and_reversal.ipynb` | 去噪特征集导出、纯 Python 反转打分验算、LINCS 5,425 化合物重排与对比图（`figs/lincs_reversal_vs_woi_penalty.png`） | 本地 `.venv` | ✅ 已完成 |
| `src/clients/{http_utils,opentargets,chembl,fda_label,pubmed,clinicaltrials}.py` | 统一冻结快照底座（`SnapshotClient`）+ 5 大权威生物医药/生殖安全 MCP-ready 客户端 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/12_bio_clients_dev.ipynb` | Part I（Open Targets + MGI 小鼠表型红线）+ Part II（ChEMBL/openFDA/PubMed/ClinicalTrials 联合压测与严格 JSON 验收） | 本地 `.venv` | ✅ 已完成 |
| `src/evidence_aggregator.py` | 五库合流引擎（`audit_drug_candidate` / `build_candidate_dossier` / `audit_target_candidate`）+ **FS3 v0.2** + **创新点 4 模态分流** + 引用白名单 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/13_candidate_evidence_dossier.ipynb` | 20 药（14 LINCS 临床 Top + 6 定标对照）+ 4 标杆靶点端到端审计、导出 CSV/JSON 与全景图（`figs/week3_candidate_dossier_overview.png`） | 本地 `.venv` | ✅ 已完成 |
| `notes/week3_repurposing_and_clients_summary.md` | 第 3 周技术报告：FS3 v0.2 拦截发现、5 大 API 踩坑与快照设计、靶点级审测对论文 1 的支撑 | Markdown 笔记 | ✅ 已完成 |
| `notes/endodrug_bench_v01_seed.md` | `EndoDrug-Bench` v0.1 四类分层种子清单（24 项药物与靶点，含显性/隐性生殖风险锚点） | Markdown 笔记 | ✅ 已完成 |
| `notes/agent_benchmark_templates.md` | 顶刊模板精读：Ferber (*Nature Cancer* 2025)、OriGene 与 TxAgent (`arXiv:2503.10970`) 三大标杆架构映射 | Markdown 笔记 | ✅ 已完成 |

### 第 4 周：Agent 工程化、12 工具 `FastMCP`、`LangGraph` 状态机与零幻觉引用护栏 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `src/agent/{schemas,llm_client}.py` + `.env.example` | `Pydantic v2` 强类型审计契约与模型无关 OpenAI 兼容客户端（`dotenv_values` 隔离、Token/费用埋点、独立 Judge 扩展） | 本地 `.venv` | ✅ 已完成 |
| `notebooks/14_llm_pydantic_and_native_tool_loop.ipynb` | DeepSeek 结构化校验实测 + 手写 ~50 行原生 `while tool_calls:` 循环 + `Brequinar`/`raloxifene` 裸答对比 | 本地 `.venv` | ✅ 已完成 |
| `src/heca_query.py` + `src/mcp_server/{server,client_bridge}.py` | HECA/LINCS 高速内存查询引擎 + 12 工具 `FastMCP("EndoSafe-MCP")` 服务器 + 官方 MCP `stdio` 子进程桥接器 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/15_fastmcp_server_and_client.ipynb` | `FastMCP` 子进程 `list_tools()` 12/12 校验与 4 项真实协议调用（与直调 100% 一致，0 Token） | 本地 `.venv` | ✅ 已完成 |
| `src/agent/{state,graph,citation_guardrail,runner}.py` | `LangGraph` 4 步不可跳过审计状态机 + 3 层程序级引用真伪硬核验（自愈回环 + `sanitize_report`）+ `Audit`/`Discovery` 双入口调度器 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/16_langgraph_audit_pipeline.ipynb` | `fenoprofen`/`Tranilast`/`PROK1` 4 步状态机实测、Mermaid 拓扑图 + 投毒报告 6/6 违规拦截与清洗归零压测 | 本地 `.venv` | ✅ 已完成 |
| `src/cli.py` | `argparse` 双入口命令行工具（`endosafe audit` / `discover`，支持 `--use-mcp`、红绿灯摘要与核验印章输出） | 本地 `.venv` | ✅ 已完成 |
| `notebooks/17_agent_vs_bare_llm_preview.ipynb` | 9 项 `EndoDrug-Bench` 种子「裸 DeepSeek vs EndoSafe-Agent」定量预演 + NCBI/CT.gov 实时验真 + 3 联图（`figs/week4_bare_vs_agent_preview.png`） | 本地 `.venv` | ✅ 已完成 |
| `notes/week4_mcp_and_agent_summary.md` | 第 4 周技术总结：4 阶架构演进、工程踩坑、`infliximab` MGI GoF 科学发现与 3 个论文 Fig. 4d 裸模型翻车实录 | Markdown 笔记 | ✅ 已完成 |

### 第 5 周：`EndoSafe-Agent v0.5.0` 收官——4 档 3 层 Eval Harness、Web Demo 与 Docker 交付 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `notes/eval_methodology_notes.md` | 顶刊评测模板精读（RxSafeBench `arXiv:2511.04328` + Liu *Genome Biology* 2026）与 3 层指标/6 类误差定义 | Markdown 笔记 | ✅ 已完成 |
| `benchmarks/endodrug_bench_v01.jsonl` + `scripts/build_frozen_snapshot.py` + `benchmarks/snapshots/v0.1_manifest.json` | 24 项机读评测基准 + 326 文件离线冻结快照（24/24 零联网复现、SHA-256 校验） | 本地 `.venv` | ✅ 已完成 |
| `src/eval/{schema,arms,citation_verifier,rubric_judge,error_taxonomy,metrics}.py` | 4 档受控消融（断点续跑）+ 2-Tier 反张冠李戴验真 + 盲评 5 维 Rubric Judge + 6 类误差归因 + 1,000× Bootstrap CI | 本地 `.venv` | ✅ 已完成 |
| `notebooks/18_endodrug_bench_v01_eval.ipynb` | 24×4=96 次全量离线消融实测、2 张 300 DPI 主图（`figs/v05_4arm_ablation_overview.png`、`figs/v05_error_taxonomy_and_difficulty.png`）与 10 例盲抽校准手册 | 本地 `.venv` | ✅ 96/96 PASS |
| `pyproject.toml` + `app/{streamlit_app,demo_helpers}.py` | 分层现代打包（`endosafe` CLI）+ 3-Tab Streamlit 交互式 Web Demo + 2 张 2× Retina 演示图（`figs/v05_web_demo_*.png`） | 本地 + Docker | ✅ 已完成 |
| `Dockerfile` + `.dockerignore` + `docker-compose.yml` | 328 MB 轻量容器化生产部署（无 `.env` 泄露，4 项真机验收全绿） | OrbStack Docker | ✅ 4/4 PASS |
| `tests/test_eval_harness.py` + `tests/test_web_and_packaging.py` (+ 全仓测试) | 26 项 Eval Harness + Web/Packaging 离线测试（**全仓本地与 Docker 双端 119/119 PASS**） | 本地 + Docker | ✅ 119/119 PASS |
| `notes/week5_v05_release_summary.md` + `README.md` + `v0.5.0` Tag | `v0.5.0` 正式发布总结、国际英文主页与双端安全防泄露封版 | Git Release | ✅ `v0.5.0` |

---

## 工作约定

1. **严禁大数据与凭据入库**：`.gitignore` 与 `.dockerignore` 双重屏蔽 `data/`、`data/cache/`、`data/frozen_snapshots/`、`*.h5ad`、`*.csv`、`output/`、`.venv/`、`.env`（仅保留 `.env.example`）。每次提交与打包前执行 `git check-ignore -v .env data/ output/` 与镜像 `/app` 目录核查。
2. **MCP 零重构与 Zero-Leakage 规范**：工具函数统一使用基础类型参数、纯 Python JSON 返回值（零 `NaN`）；Agent System Prompt 与确定性规则严禁写死任何 `EndoDrug-Bench` 药物/靶点个案特判（由 `tests/test_eval_harness.py` 自动断言保护）。
3. **重计算在云端、工程在本地**：全量 HECA（`16.01 GB`）与异位病灶单细胞图谱永久存 Google Drive `/content/drive/MyDrive/endo-learning/`，本机运行 `mini_heca_10k.h5ad`、LINCS 重定位、5 库快照与可信 Agent 工程。

---

_首次建立：2026-12-01 ｜ 第 1 周收口：2026-12-08 ｜ 第 2 周收口：2026-12-14 ｜ 第 3 周收口：2026-12-22 ｜ 第 4 周收口（v0.4）：2026-12-27 ｜ 第 5 周正式封版（v0.5.0）：2027-01-03_
