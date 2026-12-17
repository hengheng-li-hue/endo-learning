# endo-learning

内异症（Endometriosis）单细胞 + AI 课题的**编程学习与分析仓库**。  
配套计划：Obsidian `课题和职业规划/周计划.md`、`[[博士职业发展与学习规划（2026-2030）]]`、`[[EndoSafe-Agent课题设计与论文蓝图]]`。

定位：第 1 周零基础入门 Python / Scanpy 并打通双端算力与数据库 API；第 2 周起进入 HECA 全量去混杂、伪重复校正与双隔室保生育靶点实战。

---

## 双端运行环境与分工规范

| 运行端 | 计算资源 / 内核 | 数据存储路径 | 适用任务 |
|---|---|---|---|
| **本地 Mac** | `.venv`（`Python 3.11.18`，16 GB 内存） | 本机 `endo-learning/data/`（仅存小数据，**不入 Git**） | 写代码、跑 `mini_heca_10k.h5ad`（1 万细胞，185.5 MB）、调生物 API、Git 提交 |
| **Google Colab Pro** | **51 GB High-RAM**（CPU 运行时，用完即断） | **5 TB Google Drive**：`/content/drive/MyDrive/endo-learning/{data,outputs,checkpoints}` | 存完整 HECA（`16.01 GB`，313,527 细胞）、跑全量去混杂与整合分析 |

### 1. 本地环境安装与开工（`uv`）

```bash
cd endo-learning
uv venv --python 3.11
source .venv/bin/activate

uv pip install jupyter ipykernel pandas numpy matplotlib seaborn \
               scanpy anndata leidenalg requests pydeseq2 gseapy liana
```

日常打开 IDE 后，在 Notebook 右上角选择 **`.venv (Python 3.11.18)`** 内核；不确定环境是否正常时可先跑 `notebooks/00_env_check.ipynb`。

### 2. Colab ↔ 本地双向协作流

- **代码自动切换路径**：需要上 Colab 的 Notebook 顶部统一使用 `IN_COLAB = os.path.exists("/content")` 自动识别运行环境并指向 `Google Drive` 或本地目录。
- **涉及 `drive.mount("/content/drive")` 时去 Colab 网页端运行**：IDE 插件暂不支持网盘 OAuth 弹窗。
- **Colab 回传 Git 标准流（已固化进 [AGENTS.md](AGENTS.md)）**：因 Colab 网页端直推 GitHub 易受浏览器 OAuth 拦截，跑完后点 `File → Download → Download .ipynb` 下载到本地 `~/Downloads/`，向 Agent 发送 **「下好了」** / **「同步 Colab」**，即可自动校对输出、覆盖归档、清理大文件并 `commit & push`。
- **算力成本卫生**：Colab 跑完及时执行 `Runtime → Disconnect and delete runtime`。

---

## 目录结构

```text
endo-learning/
├── AGENTS.md        # 项目级 Agent 自动协作规则（「下好了」一键同步等）
├── data/            # 数据目录（.gitignore 拦截，绝不入 Git）
│   ├── raw/         #   只读原始测试数据（如 pbmc3k）
│   └── processed/   #   本机小样本与轻量结果（mini_heca_10k.h5ad、heca_secretory_degs/、woi_protective_genes.csv、heca_secretory_ccc_top.csv）
├── notebooks/       # 第 1–2 周学习与实战 Notebook（00–10）
├── src/             # 可复用 Python 模块（paths.py、heca_preprocess.py 等）
├── scripts/         # 辅助脚本
├── notes/           # 论文精读、HECA 复现总结与异位病灶/药物重定位调研笔记
├── figs/            # 正式科研图件（Marker、Pseudobulk 火山图/敏感性、GSEA 通路、LIANA 通讯）
├── output/          # 运行产物（不入 Git）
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
| `notebooks/06_api_warmup.ipynb` | Open Targets GraphQL（`drugAndClinicalCandidates`/`safetyLiabilities`）+ PubMed API 查询 `PGR` | 本地 `.venv` | ✅ 已完成 |
| `notes/heca_reading_notes.md` | HECA 主论文精读 4 问、官方仓库代码入口与 313,527 细胞实测轮廓 | Markdown 笔记 | ✅ 已完成 |

### 第 2 周：HECA 去混杂、供体级 DEG、通路富集与细胞间通讯 ✅

| 文件 | 核心内容 | 运行端 | 状态 |
|---|---|---|---|
| `src/heca_preprocess.py` | 模块 A 去混杂过滤（`main` / 纯 `C` vs `E` 敏感性口径）与供体层混杂体检可复用模块 | 本地 + Colab 通用 | ✅ 已完成 |
| `notebooks/07_heca_markers_and_qc.ipynb` | HECA Fig. 2–3 核心谱系/周期 Marker 验真与模块 A 去混杂清洗（输出 `figs/heca_mini_markers_dotplot.png`） | 本地 `.venv` | ✅ 已完成 |
| `notebooks/08_pseudobulk_deg_prototype.ipynb` | 供体级 Pseudobulk + `PyDESeq2`（`~ dataset + Group`）本地小样本原型与共线性体检 | 本地 `.venv` | ✅ 已完成 |
| `notebooks/08_pseudobulk_deg_full.ipynb` | 全量自然分泌期 4 亚群供体级 DEG、论文 `DKK1/GREB1/IGF1/IGF2` 验真与纯 `C` vs `E` 敏感性分析（输出 2 张图 + 4 份全量 DEG） | Colab 51G | ✅ 已完成 |
| `notebooks/09_pathway_and_woi_baseline.ipynb` | 全量分泌期 DEG Pre-ranked GSEA/ORA 通路富集（`figs/heca_secretory_pathways.png`）与第一版着床窗保护红线 `woi_protective_genes.csv` | 本地 `.venv` | ✅ 已完成 |
| `notebooks/10_cell_communication_liana.ipynb` | 双端自适应 `LIANA+` 细胞通讯分析：全量 72,843 细胞分泌期基质–上皮–髓系 Ctrl vs Endo 对比（`figs/heca_secretory_ccc_dotplot.png`） | 本地练手 + Colab 51G | ✅ 已完成 |
| `notes/heca_reproduction_summary.md` | 串联本周 5 张核心图的 1 页结构化 HECA 复现总结、纯 `C` vs `E` 稳健信号与着床窗避坑红线 | Markdown 笔记 | ✅ 已完成 |
| `notes/ectopic_datasets_scout.md` | UCSF Sirota 药物重定位仓库接口与 `Tan 2022 (GSE179640)` / `Fonseca 2023 (GSE213216)` 异位病灶数据集踩点 | Markdown 笔记 | ✅ 已完成 |

---

## 工作约定

1. **严禁大数据入库**：`.gitignore` 屏蔽 `data/`、`*.h5ad`、`*.csv`、`output/`、`.venv/`。每次提交前用 `git status` 检查，定期用 `git log --stat` 复核。
2. **明确提交记录**：每次有效工作后及时提交，提交信息写清改了什么。
3. **重计算在云端、调试在本地**：全量 HECA（`16.01 GB`）永久存 Google Drive `/content/drive/MyDrive/endo-learning/data/raw/endometriumAtlasV2_cells_with_counts.h5ad`，本机仅加载 `mini_heca_10k.h5ad` 调试代码。

---

## 参考资源

- **HECA 主论文**：Marečková et al., *Nature Genetics* 56, 1925–1937 (2024)
- **HECA 官方代码库**：<https://github.com/ventolab/Human-Endometrial-Cell-Atlas_HECA>
- **Reproductive Cell Atlas 门户**：<https://www.reproductivecellatlas.org/endometrium_reference.html>
- **UCSF Sirota Lab 药物重定位参考仓库**：<https://github.com/dtm2451/EndometriosisDrugRepurposing>
- **Open Targets Platform**：<https://platform.opentargets.org/>
- **Scanpy 官方文档**：<https://scanpy.readthedocs.io/>

---

_首次建立：2026-12-01 ｜ 第 1 周收口：2026-12-08 ｜ 第 2 周收口：2026-12-14_
