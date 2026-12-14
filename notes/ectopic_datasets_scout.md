---
title: 下周双接口踩点：药物重定位（Sirota Lab）与异位病灶单细胞数据集调研
created: 2026-12-14
stage: 第 2 周周日收口调研（不跑重计算，直接对接第 3 周工程与双隔室建模）
tags:
  - 药物重定位
  - 异位病灶
  - LINCS
  - GEO
  - 双隔室建模
---

# 双接口调研踩点记录（药物重定位 & 异位病灶单细胞数据）

> 本文件仅作结构化调研与接口规格沉淀，供第 3 周（纯 Python 药物表达反转打分 + 4 大生物数据库 `src/` 客户端）及后续「在位 + 异位双隔室保生育靶点建模」直接落地调用。

---

## 一、药物重定位参考范式：UCSF Sirota Lab 仓库调研

- **仓库地址**：<https://github.com/dtm2451/EndometriosisDrugRepurposing>
- **对应研究**：Oskotsky / Bunis / Sirota Lab（预印本 `doi: 10.1101/2022.12.20.22283736`），应用基于转录组表达反转的计算药物重定位流程，从 FDA 获批老药中筛选内异症候选治疗药物（代表候选：非诺洛芬 `fenoprofen`、辛伐他汀 `simvastatin`、伯氨喹 `primaquine`）。

### 1. 仓库核心文件与流程拆解
| 仓库文件 | 作用说明 |
| :--- | :--- |
| `ALL.rds`（16.3 MB） | 上游 `EndometrialDeconvolution` 仓库产出的合并基因芯片对象（Affymetrix HG-U133 Plus 2.0，经 `justRMA` + `ComBat` 批次校正与临床元数据清洗） |
| `1_DifferentialExpression_EndometriosisStratifications.Rmd` | 按**月经周期分期**（`PE` 增殖期 / `ESE` 分泌早期 / `MSE` 分泌中期）与 **rASRM 临床分期**（`I-II` / `III-IV` / 未分层 `~ disease + phase`）分层运行 `limma` 差异分析并导出疾病特征表 |
| `figure_5.ipynb` | 候选药物验证与 EHR / 图件可视化代码 |

### 2. 疾病输入特征格式与药物扰动库来源
- **疾病输入特征格式（Disease Signature）**：
  - 使用 `limma::topTable(..., adjust="BH")` 导出每层 DEG 表格，包含列：`logFC`、`AveExpr`、`t`、`P.Value`、`adj.P.Val`、`B`、`probe.id`、`symbols`（探针映射到官方 Gene Symbol / Entrez ID）；
  - 筛选门槛：`adj.P.Val < 0.05` 且 `|logFC| > log2(2) = 1.0`，按 `logFC` 正负拆分为**疾病上调基因列表（Up）**与**疾病下调基因列表（Down）**。
- **药物扰动库与反转打分原理**：
  - **扰动库来源**：Broad Institute **Connectivity Map（CMap / LINCS L1000）** 转录组药物扰动图谱；
  - **核心假设（Expression Reversal）**：若某 FDA 获批药物处理细胞后引起的转录组变化方向与疾病特征**相反**（压低疾病上调基因、拉升疾病下调基因），则获得显著**负向连通性/反转得分（Negative Reversal Score）**，并优先挑出在跨周期、跨临床分期均一致反转的候选药。

### 3. 对我们第 3 周纯 Python 实现与课题创新的直接启示
1. **数据升级（Bulk 芯片 → 单细胞供体级 Pseudobulk）**：第 3 周不依赖 R 与芯片 `ALL.rds`，直接以本周产出的全量 HECA 分泌期 DEG（`data/processed/heca_secretory_degs/` 的 `dStromal_mid` / `dStromal_early` / `Glandular_secretory` 及 `pureCE` 敏感性表）构建去噪疾病特征，在纯 Python 中对接 **LINCS L1000 共识药物扰动集**（如 `gseapy` / Enrichr `LINCS_L1000_Chem_Pert_Consensus_Sigs` 或轻量本地扰动矩阵）。
2. **核心立项差异点（为什么必须加“着床窗红线惩罚 FS3 + 生殖安全审计”）**：
   - Sirota Lab 无约束在位表达反转把非甾体抗炎药 **`fenoprofen`（非诺洛芬，非选择性 COX-1/COX-2 抑制剂）** 排到最前；
   - 而我们本周构建的着床窗保护基线（`data/processed/woi_protective_genes.csv`）明确显示：**`PTGS1`（COX-1）是正常分泌期腔上皮 `Luminal` 的 Tier 1 核心着床开关基因**（表达比例 `88.5%`，相对增殖期 `log2FC = +5.65`），临床上着床窗期使用非选择性 NSAIDs 具有明确抑制胚胎着床风险！
   - 这直接为第 3 周 **「无约束反转 vs 叠加 WOI 惩罚（FS3 v0.1）」** 对比实验与后续《换题论证报告》提供了极具说服力的反面锚点案例。

---

## 二、公开「异位病灶（Ectopic Lesions）」单细胞数据集调研

HECA 主图谱（313,527 细胞）仅涵盖**在位内膜（eutopic endometrium）**，为支撑后续「**清除异位病灶 vs 保护在位着床窗**」双隔室联合打分，重点锁定以下 2 套顶级公开异位病灶单细胞数据集（且二者的*在位*样本已被 HECA 整合，与本周基线天然同源）：

| 维度 | 数据集 1：Tan et al., *Nat Cell Biol* (2022) | 数据集 2：Fonseca et al., *Nat Genet* (2023) |
| :--- | :--- | :--- |
| **论文与 PMID** | *Single-cell analysis of endometriosis reveals a coordinated transcriptional programme driving immunotolerance and angiogenesis across eutopic and ectopic tissues*（`PMID: 35864314`） | *Single-cell transcriptomic analysis of endometriosis*（`PMID: 36624343`） |
| **GEO 编号** | **`GSE179640`**（59 个 GEO 样本） | **`GSE213216`**（51 个 GEO 样本） |
| **总细胞数与队列规模** | **>122,000 细胞**（27 名受试者：19 例内异症 + 8 例对照，含 31 份活检及患者来源类器官） | **>370,000 细胞**（50 份组织样本，目前最大规模异位病灶单细胞图谱） |
| **覆盖组织隔室** | • 腹膜异位病灶（Peritoneal lesions）<br>• 卵巢巧克力囊肿（Endometrioma）<br>• 配对在位内膜 + 正常对照内膜 + 类器官 | • **卵巢巧囊 Endometriomas（n = 8）**<br>• **腹膜/深部浸润病灶 Lesions（n = 28）**<br>• 在位内膜（n = 10）<br>• **正常对照卵巢 Unaffected ovary（n = 4）**<br>• **正常对照腹膜 Endometriosis-free peritoneum（n = 4）** |
| **可用数据格式与直达入口** | • **有现成预处理 `.h5ad`**：JAX Single Cell Portal（<https://singlecell.jax.org/datasets/endometriosis-2022>）<br>• 配套 Scanpy 代码：<https://github.com/TheJacksonLaboratory/endometriosis-scrnaseq><br>• GEO 原始打包：`GSE179640_RAW.tar` + `GSE179640_organoid_cellhashing_mapping.xls.gz` | • GEO 10x Chromium 表达矩阵打包：`GSE213216_RAW.tar`（<https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE213216>）<br>• GEO 暂未提供单文件合并 `.h5ad`，需在 Colab 51G 读取 10x 矩阵后合并存 `.h5ad` 入 5 TB Drive |
| **与 HECA 的衔接价值** | **首推快速切入集**：可直接下载现成 `.h5ad`，快速抽取腹膜/卵巢异位病灶亚群，用 HECA 官方 `tutorials/query_to_ref_mapping.ipynb`（`scArches`）一键映射到 HECA 注释空间 | **首推严格对照验证集**：同时含 **正常腹膜（n=4）与正常卵巢（n=4）** 解剖学对照，能精准区分“异位病灶真实病理特征”与“腹膜/卵巢组织背景差异”，还可辅助评估卵巢颗粒/间质细胞安全性 |

---

## 三、第 3 周与后续双隔室接入路线建议

1. **第 3 周（纯本机轻量工程周，不开 Colab）**：先基于本周落盘的在位分泌期 DEG + `woi_protective_genes.csv` 跑通 `src/drug_repurposing.py`（Sirota 反转打分 + FS3 保生育惩罚 v0.1）与 `src/clients/` 四大生物数据库客户端（Open Targets / ChEMBL / PubMed / ClinicalTrials.gov）。
2. **双隔室升级阶段（Colab 51G + 5 TB Drive）**：
   - 优先从 **JAX Portal (`GSE179640`, Tan 2022)** 下载现成 `.h5ad` 存入 Drive `/content/drive/MyDrive/endo-learning/data/raw/ectopic/`，快速提取「异位病灶 vs 在位/正常腹膜」上调特征；
   - 再补充组装 **`GSE213216` (Fonseca 2023)** 的巧囊/腹膜病灶与正常腹膜/正常卵巢对照组，形成「**打击异位病灶（正向加分）+ 保护在位着床窗与卵巢（负向惩罚）**」的双隔室闭环。
