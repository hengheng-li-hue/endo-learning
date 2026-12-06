---
aliases:
  - HECA 主论文精读
doi: 10.1038/s41588-024-01873-w
tags:
  - papers/single-cell
---

# HECA 主论文精读

Marečková et al., *An integrated single-cell reference atlas of the human endometrium*, *Nature Genetics* 56, 1925–1937 (2024)。对应 Obsidian《周计划》“新周六”的四问。下文 PDF 页码从本地英文原文首页起算。[期刊原文](https://www.nature.com/articles/s41588-024-01873-w) · [补充方法](https://media.springernature.com/original/springer-static/esm/art%3A10.1038%2Fs41588-024-01873-w/MediaObjects/41588_2024_1873_MOESM1_ESM.pdf)

**主线**　作者先统一不同队列的在位内膜细胞注释，再用单核和空间数据核对细胞状态，最后在这张图谱上比较病例与对照。疾病信号主要落在已有的蜕膜化基质细胞和巨噬细胞状态上。

## 1. 整合了谁，覆盖哪些周期？

- **单细胞主图谱**有 7 套数据、**313,527 个细胞、63 名供者**。新测的 Mareckova cells（约 7.6 万细胞）充当整合锚点，合并 Wang、Garcia-Alonso、Tan、Lai、Fonseca、Huang。新测的 Mareckova nuclei 另有 **312,246 个细胞核、63 名供者**，用来核对细胞状态。两套数据共享 5 名供者，合计 **121 名独立供者、625,773 个细胞和细胞核**。定位见摘要与 Results，PDF 第 1–3 页。[Fig. 1b–d](https://www.nature.com/articles/s41588-024-01873-w#Fig1)
- **临床与组织来源**涵盖有、无内异症供者的在位内膜，也纳入自然周期和用药样本。单细胞队列中自然周期 49 名、用药 14 名。对照指无内异症供者，部分对照的无病判断来自临床病史。样本以浅表活检为主，3 份全层样本补入基底层及相邻肌层。作者从既往数据中筛选育龄期在位内膜，排除了异位病灶及绝经样本。定位见 PDF 第 2–3、14–15 页，补充说明 1。
- **Fig. 1e–f 的分母**分别是各队列捕获的细胞与各周期组的活检。Fig. 1f 的 47 份活检分布为月经期 2、增殖期 25、分泌早期 6、早中期 7、中期 6、晚期 1。另有 2 份分泌期未细分和 14 份用药活检列于扩展图。组织取样深度、解离方式、周期与用药都会影响捕获比例，尤其要留意月经期和分泌晚期的供者数。[Fig. 1e–f](https://www.nature.com/articles/s41588-024-01873-w#Fig1)

## 2. 作者怎样处理用药与周期混杂？

| 分析环节 | 作者的处理 |
| --- | --- |
| 周期分期 | 新队列将采样前至少 3 个月未用激素治疗定义为自然周期。优先由两位病理医师独立按组织学分期，无法分期时参考转录组和细胞组成。PDF 第 14 页 `Donor inclusion criteria`、`Assignment of menstrual stage`。 |
| 建图与注释 | 用药样本保留在参考图谱，用药相关转录状态以上皮最明显。scVI 以供者和研究 ID（研究 ID 仅用于单细胞）校正低维表示，先全局聚类，再按谱系细分，结合周期富集、标记基因及空间位置注释。作者从整合特征中剔除的是细胞分裂周期基因，月经周期保留为生理信息。PDF 第 15–16 页、扩展数据 Fig. 5、补充说明 1。 |
| 病例对照差异丰度 | 用单核数据做 Milo 邻域丰度分析，即比较每份样本落在相似细胞邻域内的计数。排除用药供者，基质和上皮在相应周期内比较。补充说明 5 记载免疫分析把月经周期放进模型作协变量。Fig. 5a、补充说明 5。 |
| 病例对照差异表达与通讯 | 差异表达限于未用外源激素的浅表活检，按供者和细胞类型聚合表达后用 limma-voom。补充说明 7 未明确记载把月经周期加进表达模型。CellPhoneDB 同样排除用药供者，只在空间和周期上可能共存的细胞状态之间预测通讯。PDF 第 16 页、补充说明 7。 |

**复现时需核对的一处差异**　补充说明 5 写明免疫丰度模型纳入月经周期，但本地克隆的免疫分析本只有 `~ Group`，输入设计表也未列周期。Fig. 5a 最终使用的免疫模型尚待确认。[作者仓库对应 notebook](https://github.com/ventolab/Human-Endometrial-Cell-Atlas_HECA/blob/244c282c20c3efd53707e3eb9f58bbd1cbd56ad7/DCA/dca2_MILOanalysis_nuclei_immune_both.ipynb)

**模块 A 的含义**　例如病例集中在分泌中期、对照集中在早期，混在一起比较 `DKK1` 会把正常周期差异带进疾病估计。先检查供者层面的 `队列 × 周期 × 病例状态 × 用药` 分布，再在有可比样本的层内比较，并对仅靠表达推断周期的样本做敏感性分析。Fig. 1 的低维整合与这一步解决的是不同问题。

## 3. 哪些细胞状态和标记值得记？

| 谱系 | 关键亚群与代表标记 |
| --- | --- |
| 功能层基质 | 增殖期 **eStromal**（`TUNAR/F13A1/FOXL2/CRABP2`，另有 cycling 群），月经期及早增殖期 **eStromal MMPs**（`MMP1/MMP3/MMP10/INHBA`）。分泌期 **dStromal early**（`PLCL1/PCSK6/TPPP3`）、**mid**（`DKK1/SCARA5/CXCL13`）、**late**（`LEFTY2/CXCL8/SMAD7`）。mid 和 late 的 `ESR1/PGR` 表达均较低。 |
| 基底层与增殖期上皮 | 基底腺 **SOX9 basalis**（`SOX9/CDH2/AXIN2/ALDH1A1`）。功能层腺体 **SOX9 functionalis I** 也表达 `CDH2`，并富集 `PHLDA1/SLC7A11`。**II** 的 `CDH2` 较低，富集 `KMO/IHH/EMID1`。增殖期腔面 **SOX9 luminal** 富集 `LGR5/WNT7A`。 |
| 分泌期上皮 | 早期功能层腺体 **preGlandular**（`OPRK1/SUFU/CBR3/HPRT1`），腔面 **preLuminal**（`SULT1E1/VTCN1/CLDN22`）。中期常见 **Glandular**（`SCGB2A2/ABCG1`）、**Glandular secretory**（`PAEP/DPP4/GPX3`）和 **Luminal**（`LEFTY1/PTGS1/IL6`）。晚期 `FGF7+` 分泌腺群来自 1 份晚期活检，单核数据未检出。 |

- **Fig. 2 从表达读到位置。** 2a 点大小表示表达细胞比例，颜色表示处理后的平均表达。2b–c 用 Visium 空间定位和 smFISH 原位探针看到基底腺的 `SOX9/CDH2` 信号，但 `CDH2` 单独也会命中功能层 I 群。2e 的 `CBR3/OPRK1` 共定位支持早期腺体群，2f 则把早期的 preGlandular 和 preLuminal 分别定位到腺体和腔面。基底群的祖细胞身份仍属推断。PDF 第 4–5 页，补充说明 3。[Fig. 2](https://www.nature.com/articles/s41588-024-01873-w#Fig2)
- **Fig. 3 从周期状态读到通讯假设。** 3a 看基质标记，3b 比较不同周期样本的空间位置和周围上皮，支持 eStromal、dStromal early、mid 的时空分布。3c–d 据转录表达推测中晚分泌期基质的 `TGFB1/GDF7` 下降，`LEFTY2/SMAD7` 参与限制信号，`DKK1` 参与抑制 WNT。3d 曲线是机制示意，纵轴没有实测通路活性刻度。PDF 第 6–7 页，补充说明 4。[Fig. 3](https://www.nature.com/articles/s41588-024-01873-w#Fig3)

## 4. 对双隔室保生育靶点与安全审计，HECA 能回答到哪？

- **在位内膜疾病线索。** 论文未识别出内异症专属细胞状态。Fig. 5 报告病例的 dStromal mid 邻域较少、uM1 巨噬细胞邻域较多。遗传风险富集也指向 dStromal early/mid 与 uM1/uM2。病例的 dStromal early/mid 可见 `DKK1↓、GREB1↑、IGF1↑、IGF2↓`，提示 WNT 抑制及生长因子调控可能异常，表达效应较小。`PGR` 随正常蜕膜化状态也会变化，判定孕激素耐药还需要明确的治疗反应或功能证据。PDF 第 7、9–10 页。[Fig. 5](https://www.nature.com/articles/s41588-024-01873-w#Fig5)
- **对立项的边界。** HECA 可提供正常分泌期在位内膜的细胞注释、表达和空间参照。要判断靶点能否优先作用于异位病灶，同时保留着床与卵巢功能，还需独立的病灶和卵巢数据、药物扰动与功能结局。生殖安全审计还需逐条核验剂量、暴露时窗及生殖和胚胎终点证据。HECA 的细胞表达和通讯预测只能为审计提供线索。


---

## 5. 本地克隆仓库 `Human-Endometrial-Cell-Atlas_HECA` 代码入口速查

| 模块目录 | 负责任务 | 核心入口文件 |
| :--- | :--- | :--- |
| **`main_analysis/`**（39 个 `.ipynb`） | 质控、Scrublet 去双胞、scVI 批次整合、分群与细胞注释 | `rna0_detectDoublets_*.ipynb`、`rna0_denoise_nuclei_decontX.ipynb`、`rna2_integration-scVI_cells_all.ipynb`、`rna2_integration-scVI_cells_mesenchymal_clean.ipynb`、`rna2_integration-scVI_cells_epithelial_clean.ipynb`、`rna3_clustering_cells_all.ipynb`、`rna3_clustering_cells_mesenchymal_I/II.ipynb`、`rna3_clustering_cells_epithelials_I/II.ipynb` |
| **`DCA/`**（13 个 `.ipynb`） | 周期与内异症细胞丰度差异（MiloR） | `dca2_MILOanalysis_cycleBiasCTRLs_cells_immune.ipynb`、`dca2_MILOanalysis_nuclei_mesenchymal_secretory-Copy1.ipynb`、`dca2_MILOanalysis_nuclei_epithelial_secretory.ipynb`、`dca2_MILOanalysis_nuclei_immune_both.ipynb` |
| **`Endometriosis_degs/`**（6 个 `.ipynb`） | 内异症 vs 对照差异表达（limma pseudobulk） | `Endometriosis_degs1_prepare_seurat_object_cells.ipynb`、`Endometriosis_degs2_DEGanalysis_cells.ipynb`、`Endometriosis_degs3_buildTable.ipynb` |
| **`Endometriosis_fGWAS/`**（4 个 `.ipynb`） | GWAS 风险位点富集到单细胞类型 | `Endometriosis_fGWAS1_prepare_input_matrix.ipynb` → `fGWAS2` → `fGWAS3/4` |
| **`cellphoneDB/`**（6 个文件） | 细胞间通讯（CellPhoneDB v4 + LIANA+） | `cpdb3_estimate_DEGs.ipynb` → `cpdb4_prepare_data.ipynb` → `cpdb5_analysis_method3.ipynb`（含 `liana_interactions.pkl`） |
| **`visium/`**（5 个 `.ipynb`） | 空间转录组解卷积（cell2location） | `Visium_cell2location_0_prepare_input.ipynb` → `1_predictions.ipynb` → `2_visualize.ipynb` |
| **`tutorials/`**（1 个 `.ipynb`） | 新数据映射到 HECA 参考图谱（scArches） | `query_to_ref_mapping.ipynb`（后续投影异位病灶数据集可直接复用） |
| **`utils/`**（5 个文件） | 供体/文库临床表与细胞周期基因列表 | `metadata-donors.csv`、`metadata-libraries.csv`、`S_genes.tsv`、`G2M_genes.tsv` |

---

## 6. 完整 HECA `.h5ad` 实测轮廓统计（Colab 51G `backed="r"`）

> **文件**：`/content/drive/MyDrive/endo-learning/data/raw/endometriumAtlasV2_cells_with_counts.h5ad`（16.01 GB）
> **矩阵维度**：**313,527 个细胞 × 17,736 个基因**（与论文一致）；`adata.obs` 共 **25 列**：
> `['n_genes', 'sample', 'library', 'Processing', 'Treatment', '10x kit', 'percent_mito', 'n_counts', 'scrublet_score', 'genotype', 'Library_genotype', 'Group', 'Endometriosis_stage', 'Hormonal treatment', 'Binary Stage', 'Stage', 'phase', 'dataset', 'Biopsy_type', 'Tissue_sampled', 'Age', 'Endometrial_pathology', 'celltype', 'lineage', 'label_long']`

| 字段 | 分类明细（细胞数） | 对后续模块 A 与抽样的提示 |
| :--- | :--- | :--- |
| **`Group`**（3 类） | `Ctrl_Superficial` (145,200) ｜ `Endo_Superficial` (145,093) ｜ `Ctrl_whole_uterus` (23,234) | 全层子宫（23,234）全部为对照，内异症均为浅表活检 |
| **`Biopsy_type`**（2 类） | `Superficial_Eutopic` (290,293) ｜ `Whole_Uterus` (23,234) | 做病例 vs 对照比较时应统一限定 `Superficial_Eutopic` |
| **`Endometriosis_stage`**（6 类） | `0` (168,434) ｜ `1` (39,879) ｜ `2` (47,705) ｜ `3` (8,191) ｜ `4` (43,088) ｜ `TBC` (6,230) | rASRM I–IV 期齐全 |
| **`Endometrial_pathology`**（5 类） | `C` (168,434) ｜ `E` (112,013) ｜ `E + F` (14,739) ｜ `E + A` (13,937) ｜ `E + A + F` (4,404) | **重要发现**：内异症组合并肌瘤（F）/腺肌症（A）占 ~3.3 万细胞，敏感性分析可限定纯 `C` vs `E` |
| **`Binary Stage`**（4 类） | `Secretory` (146,726) ｜ `Proliferative` (109,431) ｜ `Hormones` (52,951) ｜ `Menstrual` (4,419) | **外源激素组占 52,951 细胞（16.9%）**，主分析直接用 `Binary Stage != "Hormones"` 过滤 |
| **`Stage`**（16 类） | 分泌期：`Secretory Mid` (49,623)、`Early` (41,382)、`Early-Mid` (40,619)、`Secretory` (11,033)、`Late` (4,069)<br>增殖期：`Proliferative` (69,188)、`Early` (30,999)、`Late` (5,972)、`Disordered` (3,272)<br>月经期：`Menstrual` (4,419)<br>激素组：`Hormones` (21,614)、`Hormones (Proliferative Early)` (11,559)、`Hormones (Inactive)` (8,245)、`Hormones Menstrual` (5,754)、`Hormones (Secretory Early)` (3,541)、`Menopause_Hormones` (2,238) | 分泌早/早中/中期合计 >13 万细胞；注意过滤 `Menopause_Hormones`（2,238）与 `Proliferative Disordered`（3,272） |
| **`Hormonal treatment`**（8 类） | `nan` (252,243) ｜ `-` (8,333) ｜ `norethindrone/E2:1/20` (26,376) ｜ `norethindrone/E2:1/10` (6,331) ｜ `Wiley protocol` (6,230) ｜ `Mirena coil` (6,022) ｜ `Desogestrel` (5,754) ｜ `Progesterone and estrogen pellets` (2,238) | 记录了具体激素方案，可留作独立扰动对照臂 |
| **`dataset`**（7 类） | `Mareckova` (76,567) ｜ `Huang` (72,481) ｜ `Wang` (54,465) ｜ `Tan` (41,040) ｜ `GarciaAlonso` (31,985) ｜ `Fonseca` (24,630) ｜ `Lai` (12,359) | 与论文 Fig. 1b 完全一致 |
| **`lineage`**（4 类） | `Mesenchymal` (159,605) ｜ `Epithelial` (90,563) ｜ `Immune` (45,716) ｜ `Endothelial` (17,643) | 间质 50.9%、上皮 28.9%、免疫 14.6%、内皮 5.6% |
| **`celltype`**（36 类，Top 20） | `eStromal` (55,612)、`dStromal_mid` (43,790)、`Immune_Lymphoid` (34,456)、`dStromal_early` (16,804)、`Venous` (15,494)、`eHormones` (14,381)、`Glandular` (13,050)、`SOX9_functionalis_II` (12,583)、`dStromal_late` (12,209)、`preGlandular` (11,840)、`Immune_Myeloid` (11,260)、`Luminal` (10,250)、`Glandular_secretory` (8,610)、`eStromal_cycling` (7,741)、`ePV_2` (7,012)、`Ciliated` (5,236)、`sHormones` (4,132)、`Cycling` (4,129)、`eStromal_MMPs` (3,993)、`ePV_1b` (2,754) | 独立激素群 `eHormones` (14,381) / `sHormones` (4,132) 清晰可见；着床窗核心群 `dStromal_mid` (43,790) 与 `Luminal` (10,250) 样本量充足 |
