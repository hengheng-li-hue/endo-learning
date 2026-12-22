# endo-learning

内异症（Endometriosis）单细胞 + AI 课题（`EndoSafe-Agent`）的**编程学习、生信计算与工具工程仓库**。  
配套计划：Obsidian `科研项目/博士课题-创新方向探索/周执行计划.md`、`[[博士职业发展与学习规划（2026-2030）]]`、`[[EndoSafe-Agent课题设计与论文蓝图]]`。

定位：前 3 周打通 Python/Scanpy、HECA 全量去混杂与供体级分析、纯 Python 药物重定位（FS3 v0.2）及 5 大权威生物数据库 MCP-ready 客户端底座；第 4–6 周进入 `FastMCP` + `LangGraph` + 引用硬核验 + `EndoDrug-Bench` 3 层 Eval 专项。

---

## 双端运行环境与分工规范

| 运行端 | 计算资源 / 内核 | 数据存储路径 | 适用任务 |
|---|---|---|---|
| **本地 Mac** | `.venv`（`Python 3.11.18`，16 GB 内存） | 本机 `endo-learning/data/`（仅存小数据与冻结快照，**不入 Git**） | 写模块化 `src/` 代码、跑 `mini_heca_10k.h5ad`（1 万细胞）、LINCS 重定位与 5 库 API 客户端、`pytest` 测试、Git 提交 |
| **Google Colab Pro** | **51 GB High-RAM**（CPU 运行时，用完即断） | **5 TB Google Drive**：`/content/drive/MyDrive/endo-learning/{data,outputs,checkpoints}` | 存完整 HECA（`16.01 GB`，313,527 细胞）与后续异位病灶单细胞图谱、跑全量去混杂与整合分析 |

### 1. 本地环境安装与开工（`uv`）

```bash
cd endo-learning
uv venv --python 3.11
source .venv/bin/activate

uv pip install jupyter ipykernel pandas numpy matplotlib seaborn \
               scanpy anndata leidenalg requests pydeseq2 gseapy liana pytest
```

日常打开 IDE 后，在 Notebook 右上角选择 **`.venv (Python 3.11.18)`** 内核；运行自动化测试使用：

```bash
.venv/bin/python -m pytest -v
```

### 2. Colab ↔ 本地双向协作流

- **代码自动切换路径**：需要上 Colab 的 Notebook 顶部统一使用 `IN_COLAB = os.path.exists("/content")` 自动识别运行环境并指向 `Google Drive` 或本地目录。
- **涉及 `drive.mount("/content/drive")` 时去 Colab 网页端运行**：IDE 插件暂不支持网盘 OAuth 弹窗。
- **Colab 回传 Git 标准流（已固化进 [AGENTS.md](AGENTS.md)）**：跑完后下载 `.ipynb` 到 `~/Downloads/`，向 Agent 发送 **「下好了」** / **「同步 Colab」**，自动校对输出、覆盖归档并 `commit & push`。
- **算力成本卫生**：Colab 跑完及时执行 `Runtime → Disconnect and delete runtime`。

---

## 目录结构

```text
endo-learning/
├── AGENTS.md        # 项目级 Agent 自动协作规则（「下好了」一键同步、逐行中文注释约定等）
├── data/            # 数据与冻结快照目录（.gitignore 拦截，绝不入 Git）
│   ├── raw/         #   只读原始测试数据（如 pbmc3k）
│   ├── cache/       #   API 带时间戳冻结快照（SnapshotClient 自动读写）与 LINCS GMT 快照
│   └── processed/   #   本机小样本、全量分泌期 DEG、WOI 基线、LINCS 候选表与五库证据档案 (.csv/.json)
├── notebooks/       # 第 1–3 周学习与实战 Notebook（00–13）
├── src/             # 可复用工程模块（MCP-ready）
│   ├── paths.py                 # 统一路径管理
│   ├── heca_preprocess.py       # 模块 A：HECA 去混杂过滤与供体层混杂体检
│   ├── drug_repurposing.py      # 纯 Python KS/方向反转打分 + Tier 2 WOI 着床窗惩罚
│   ├── evidence_aggregator.py   # 五库合流聚合引擎 + FS3 v0.2 生殖安全评级 + 创新点 4 模态分流 + 引用白名单
│   └── clients/                 # 5 大权威生物数据库 MCP-ready 客户端包
│       ├── http_utils.py        #   SnapshotClient（超时、429/5xx 退避重试、限流、带 fetched_at 快照缓存）
│       ├── opentargets.py       #   Open Targets GraphQL v4（疾病关联、4 赛道成药性、安全警示、MGI 小鼠表型）
│       ├── chembl.py            #   ChEMBL REST v3（去盐标准化、母核↔盐型机制回退、人源单蛋白 pChEMBL）
│       ├── fda_label.py         #   openFDA Drug Labeling（官方妊娠/致畸/黑框原文、防套话红线分级、set_id 溯源）
│       ├── pubmed.py            #   NCBI PubMed E-utilities（限速、内异症 + 生殖安全双路文献与真实 PMID）
│       └── clinicaltrials.py    #   ClinicalTrials.gov API v2（试验状态、why_stopped、妊娠排除扫描）
├── tests/           # pytest 离线自动化回归测试套件（31 项断言全绿）
├── notes/           # 论文精读、周阶段总结、EndoDrug-Bench 种子表与顶刊模板笔记
├── figs/            # 正式科研图件（Marker、Pseudobulk、GSEA、LIANA、LINCS/WOI、五库全景图）
├── output/          # 临时运行产物（不入 Git）
├── .gitignore
└── README.md
```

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
| `tests/test_clients_and_repurposing.py` (+ `test_block_b.py` / `test_clients_friday.py` / `test_aggregator.py`) | 正式 `pytest` 自动化离线回归测试套件（含快照缓存、5 库兜底、WOI/MGI/FDA 红线、模态分流与 14 个 MCP 入口签名体检） | 本地 `.venv` | ✅ 31/31 PASS |
| `notes/week3_repurposing_and_clients_summary.md` | 第 3 周技术报告：FS3 v0.2 拦截发现、5 大 API 踩坑与快照设计、靶点级审测对论文 1 的支撑 | Markdown 笔记 | ✅ 已完成 |
| `notes/endodrug_bench_v01_seed.md` | `EndoDrug-Bench` v0.1 四类分层种子清单（24 项药物与靶点，含显性/隐性生殖风险锚点） | Markdown 笔记 | ✅ 已完成 |
| `notes/agent_benchmark_templates.md` | 顶刊模板预读：Ferber (*Nature Cancer* 2025) & OriGene 架构与评测要点映射 | Markdown 笔记 | ✅ 已完成 |

---

## 工作约定

1. **严禁大数据与凭据入库**：`.gitignore` 屏蔽 `data/`、`data/cache/`、`*.h5ad`、`*.csv`、`output/`、`.venv/`、`.env*`。每次提交前用 `git status` 与 `git log --stat` 复核。
2. **MCP 零重构规范**：`src/clients/` 与 `src/evidence_aggregator.py` 公开函数统一使用基础类型参数、清晰 docstring、纯 Python JSON 可序列化返回值（零 `NaN`/`numpy` 标量）与优雅异常捕获。
3. **重计算在云端、工程在本地**：全量 HECA（`16.01 GB`）永久存 Google Drive `/content/drive/MyDrive/endo-learning/data/raw/endometriumAtlasV2_cells_with_counts.h5ad`，本机运行 `mini_heca_10k.h5ad`、LINCS 重定位与 5 库快照工程。

---

## 参考资源

- **HECA 主论文**：Marečková et al., *Nature Genetics* 56, 1925–1937 (2024)
- **HECA 官方代码库**：<https://github.com/ventolab/Human-Endometrial-Cell-Atlas_HECA>
- **UCSF Sirota Lab 药物重定位参考仓库**：<https://github.com/dtm2451/EndometriosisDrugRepurposing>
- **Open Targets Platform**：<https://platform.opentargets.org/>
- **ChEMBL REST API v3**：<https://www.ebi.ac.uk/chembl/api/data/docs>
- **openFDA Drug Labeling API**：<https://open.fda.gov/apis/drug/label/>
- **ClinicalTrials.gov API v2**：<https://clinicaltrials.gov/data-api/api>

---

_首次建立：2026-12-01 ｜ 第 1 周收口：2026-12-08 ｜ 第 2 周收口：2026-12-14 ｜ 第 3 周收口：2026-12-22_
