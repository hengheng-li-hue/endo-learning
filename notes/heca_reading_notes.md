# HECA 主论文精读与代码仓库摸底笔记

> **主论文**：Marečková, M., Garcia-Alonso, L., et al. *An integrated single-cell reference atlas of the human endometrium*. **Nature Genetics** 56, 1925–1937 (2024). DOI: `10.1038/s41588-024-01873-w`
> **官方数据门户**：<https://www.reproductivecellatlas.org/endometrium_reference.html>
> **本地克隆代码库**：`Human-Endometrial-Cell-Atlas_HECA`（`https://github.com/ventolab/HECA-Human-Endometrial-Cell-Atlas`）

---

## 一、主论文核心问题精读（对照核验版）

### 问题 1：HECA 整合了哪些数据集、总细胞数、涵盖哪些临床分组？

1. **总体规模（双模态互相印证）**：
   - 论文共分析约 **626,000 个高质量细胞与细胞核**，来自 **121 名育龄期女性**（注：scRNA-seq 63 人 + snRNA-seq 63 人，其中 **5 人重叠**，故总独立个体为 121 人；Discussion 中也提到约 614,000 个高质量细胞/核用于空间映射分析）。
   - **主参考图谱 HECA（scRNA-seq）**：**313,527 个细胞**，来自 **63 名女性**，整合 **7 个数据集**（6 个公开 + 1 个新测锚定数据集）：
     | 数据集 | 来源 / 登录号 | 细胞数（约） | 说明 |
     | :--- | :--- | :---: | :--- |
     | **Marečková (cells)**（新测） | ArrayExpress `E-MTAB-14039` | ~76k | **锚定数据集（anchor dataset）**，临床特征覆盖已有公开集，用于校正数据集批次效应同时保留生物学信号 |
     | **Wang et al. (2020)** | GEO `GSE111976` | ~54k | 自然周期正常内膜 |
     | **Garcia-Alonso et al. (2021)** | ArrayExpress `E-MTAB-10287` / `E-MTAB-9260` | ~32k | 含 3 例非妇科死亡捐献者的**全层子宫（whole uterus，含功能层+基底层+肌层）**及 Visium 空间转录组 |
     | **Tan et al. (2022)** | GEO `GSE179640` | ~41k | 含内异症与激素用药样本（仅取在位内膜，剔除异位病灶） |
     | **Lai et al. (2022)** | GEO `GSE183837` | ~12k | 反复着床失败对照/在位内膜 |
     | **Fonseca et al. (2023)** | GEO `GSE213216` | ~25k | 含内异症在位内膜（仅取育龄期在位内膜，剔除异位病灶与绝经样本） |
     | **Huang et al. (2023)** | GEO `GSE214411` | ~72k | 轻度/微小内异症与对照在位内膜 |
   - **独立验证集（snRNA-seq，Marečková nuclei）**：**312,246 个细胞核**，来自 **63 名女性**（全部由同一实验室对速冻浅表活检样本测序，用来消除多实验室消化方案带来的细胞比例偏差）。

2. **临床分组与取样范围**：
   - **疾病分组**：均聚焦于**在位子宫内膜（eutopic endometrium）**，包含**内异症患者（cases，腹腔镜下按 rASRM I–IV 期确诊）**与**无内异症对照（controls）**；**明确排除了异位病灶（ectopic lesions）、绝经期女性及子宫内膜癌**（部分患者后续病理发现合并肌瘤/息肉/腺肌症等良性病变，共 n=15）。
   - **用药分组**：包含**自然周期（natural cycles，取样前至少 3 个月未使用任何激素治疗）**与**外源性激素用药（exogenous hormones）**两类人群。
   - **月经周期细分**（scRNA-seq 63 例中）：
     - 自然周期明确分期（n=47）：月经期 Menstrual（n=2）、增殖期 Proliferative（n=25）、分泌早期 Early secretory（n=6）、分泌早中期 Early-mid secretory（n=7）、分泌中期 Mid secretory（n=6）、分泌晚期 Late secretory（n=1）；
     - 另有未细分早/中/晚的分泌期（n=2）以及外源性激素用药组（n=14）。
   - **取样深度**：绝大多数为活体 Pipelle **浅表活检（主要为功能层 functionalis）**；仅 3 例器官捐献者的全层子宫包含完整的**功能层 + 基底层（basalis）+ 肌层（myometrium）**。另外在部分浅表活检中检测到少量**宫颈/宫颈管污染细胞**（间质 `HOXA13+`、上皮 `KRT5+` 以及很可能是宫颈管来源的 `MUC5B+` 上皮）。

---

### 问题 2：原作者如何处理「外源性激素用药」与「月经周期混杂因素」？（直接服务于模块 A 去混杂设计）

这是 HECA 方法学中最值得我们借鉴的防踩坑核心：

1. **严格的“自然周期”入组定义**：
   - 取样前 **≥ 3 个月**未使用任何激素类药物才算自然周期（natural cycles）；否则归入 `Hormones` 组。
2. **外源性激素对转录组的强扰动与“硬剔除”策略**：
   - 论文发现：**外源性激素会剧烈重塑全局转录组（尤其是上皮细胞）**，在 scRNA-seq 与 snRNA-seq 中都会催生出独立聚集的 `Hormones` 细胞状态（Fig. 1c 中的上皮 #16、间质 #30/#31 及 Extended Data Fig. 5）。
   - **原作者的处理方式非常果断——直接剔除，不与自然周期混算**：
     - 免疫亚群再整合时，因整合困难直接剔除了 Tan et al. 的激素用药样本；
     - **CellPhoneDB 细胞通讯分析**：剔除所有激素用药供体；
     - **Milo 细胞丰度差异分析（DCA，Fig. 4b / 5a）**：剔除所有激素用药供体；
     - **内异症 vs 对照差异基因分析（DEG，Fig. 5c,d）**：剔除所有激素用药供体。
3. **月经周期混杂的精细控制**：
   - **金标准分期**：由两位独立病理医师看 H&E 切片判定周期分期；无切片时依据单细胞转录组与细胞比例特征反推，并将分泌期细分为 `early / early-mid / mid / late` 4 个阶段。
   - **细胞增殖周期（Cell Cycle）去混杂**：先用数据驱动法（转置到基因空间聚类，找出与 `CDK1 / MKI67 / CCNB2 / PCNA` 共聚类的全部细胞周期基因）并在 scVI 整合前**整组剔除**，避免增殖信号掩盖细胞类型与生物学差异。
   - **批次与供体校正**：
     - 整合阶段：`scVI`（top 2,000 HVG，全图谱 `n_latent=32`，单谱系细分 `n_latent=64`），同时将 **`donor` 和 `study/dataset`** 作为批次协变量；
     - 内异症细胞丰度检验（`miloR`）：**按增殖期与分泌期分开跑**，且主要在单实验室测序的 `snRNA-seq` 上做，避免多实验室消化偏好造成的假阳性；
     - 内异症差异基因检验（`limma` pseudobulk）：每个 `donor × celltype` 构建 3 个 metacells（伪批量），将 **`donor (genotype)` 和 `dataset`** 纳入协变量，并在控制月经周期分期的前提下做 case vs control 比较。

> **对我们「模块 A 去混杂设计」的直接启示**：
> 1. 主分析（内异症 vs 对照靶点发现）**必须先过滤掉外源性激素用药样本**（绝不能和自然周期混为一谈）；激素组最多作为独立的“药理扰动对照臂”来验证靶点是否受激素驱动。
> 2. **必须按月经周期（尤其聚焦分泌早期/中期“着床窗”窗口）分层或协变量控制**，并以 **donor-level pseudobulk** 替代单细胞直接 Wilcoxon 检验，防止假阳性膨胀。
> 3. 做下游筛选前，记得剔除宫颈污染群（`HOXA13+`、`KRT5+`、`MUC5B+`）和肌层群（`uSMCs`、`mPV`）。

---

### 问题 3：分泌期基质细胞与上皮细胞的关键亚群及核心 Marker

#### A. 基质 / 间质细胞（Mesenchymal / Stromal）关键亚群

| 亚群名称 | 出现时期 / 空间位置 | 核心 Marker 基因 | 生物学功能与内异症相关性 |
| :--- | :--- | :--- | :--- |
| **eStromal MMPs**（新发现） | 月经期 & 增殖早期 / 功能层 | `MMP1`, `MMP3`, `MMP10`, `INHBA`, `CCL5`, `RARRES2` | 经期脱落与无瘢痕修复启动；分泌趋化因子招募巨噬细胞（`uM`） |
| **eStromal** | 增殖期 / 功能层 | `MMP11`, `CRABP2`, `FOXL2`, `TGFBI`, `ESR1+`, `PGR+` | 非蜕膜化增殖期基质 |
| **eStromal cycling** | 增殖期 / 功能层 | 细胞周期基因 + eStromal marker | 增殖活跃基质 |
| **dStromal early**（新细分） | **分泌早期** / 功能层 | `PLCL1`（孕酮诱导）, `CFD`, `PALMD` | 孕酮飙升后启动早期蜕膜化；**内异症 fGWAS 富集 Top 细胞群之一** |
| **dStromal mid**（新细分） | **分泌早中期 & 中期（着床窗核心）** / 功能层 | `DKK1`（WNT 抑制剂）, `IL15`, `C3`, `SCARA5`, `CXCL13`；**`ESR1`/`PGR` 下调** | 抑制 WNT 以驱动腺上皮分泌分化；**内异症中丰度显著降低，fGWAS 富集，且 `GREB1↑ / DKK1↓ / IGF1↑ / IGF2↓`** |
| **dStromal late**（新细分） | **分泌中晚期 & 晚期（经前）** / 功能层 | `LEFTY2`, `SMAD7`, `CXCL8`, `TRIB1`；**`ESR1`/`PGR` 下调** | 通过 `LEFTY2` + `SMAD7` 在时间末端关闭 TGFβ 信号，启动经前转变 |
| **Fibroblast basalis (C7+)** | 全周期 / **基底层** | `C7`, `CXCL12` | 通过 `CXCL12–CXCR4`、WNT（`RSPO1`）、FGF（`FGF7`）维持基底层上皮干/祖细胞生态位 |

#### B. 上皮细胞（Epithelial）关键亚群

| 亚群名称 | 出现时期 / 空间位置 | 核心 Marker 基因 | 生物学功能 |
| :--- | :--- | :--- | :--- |
| **SOX9 basalis (CDH2+)**（新发现） | 全周期 / **基底层腺体** | `SOX9`, `CDH2` (N-cadherin), `AXIN2`, `ALDH1A1`, `CXCR4` | **假定子宫内膜上皮干/祖细胞**，经后再生功能层腺体的源头 |
| **SOX9 functionalis I (CDH2+)**（新细分） | 增殖期 / 功能层腺体 | `SOX9` (高), `CDH2`, `PHLDA1`, `SLC7A11`, `DKK1` | 增殖期功能层腺上皮早期过渡态 |
| **SOX9 functionalis II**（新细分） | 增殖期 / 功能层腺体 | `SOX9` (低), `KMO`, `IHH`, `EMID1` | 增殖期功能层腺上皮分化态 |
| **SOX9 luminal (LGR5+)** | 增殖期 / 腔上皮 | `SOX9`, `LGR5`, `WNT7A`, `MMP7` | 增殖期腔上皮 |
| **preGlandular**（新发现） | **分泌早期** / 功能层腺体 | `OPRK1`, `SUFU`, `CBR3`, `HPRT1` | 孕酮升高后最早出现的分泌过渡态腺上皮 |
| **Glandular / Glandular secretory** | **分泌早中期 & 中期** / 功能层腺体 | `PAEP`, `DPP4`, `GPX3`, `SCGB2A2`, `S100P`, `ABCG1` | 成熟分泌期腺上皮（着床营养与容受性） |
| **Glandular secretory (FGF7+)**（新发现） | **分泌晚期**（仅 1 例）/ 功能层腺体 | `FGF7`, `PTPRR`, `FXYD2` | 上调创伤修复因子 `FGF7` |
| **preLuminal**（新发现） | **分泌早期** / 腔上皮 | `SULT1E1`, `CLDN22`, `VTCN1` | 分泌早期过渡态腔上皮 |
| **Luminal** | **分泌早中期 & 中期** / 腔上皮 | `LEFTY1`, `LGR5`, `PTGS1`, `IL6` | 成熟分泌期腔上皮（胚胎黏附直接界面；表达 `LEFTY1` 形成 TGFβ 顶部空间边界） |
| **preCiliated / Ciliated** | 增殖期 & 分泌期 / 腔上皮与腺体 | `CCNO`, `CDC20B`（pre）；`FOXJ1`, `PIFO`, `TP73`（成熟） | 纤毛上皮（亦表达 `LEFTY1`） |

> **关键跨谱系信号总结**：
> - **TGFβ 时空边界（Fig. 3c）**：基质分泌 `TGFB1 / GDF7`，而**顶部腔上皮/纤毛上皮表达 `LEFTY1`**、**底部肌层 `uSMCs` 表达 `LEFTY2`**（空间上下边界），**分泌晚期 `dStromal late` 表达 `LEFTY2 + SMAD7`**（时间末端边界）。
> - **内异症核心病理轴（Fig. 5）**：无“内异症特异新细胞类型”，而是**基质–免疫稳态失衡**——`dStromal mid` 丰度↓、`uM1`（促炎 `IL1B+ / TNFRSF1B+ / CEBPD+`）丰度↑；`dStromal early/mid` 出现 **WNT 持续激活（`GREB1↑, DKK1↓`）与胰岛素信号失调（`IGF1↑, IGF2↓`）**，`uM2` 上调 `IGF1`。

---

### 问题 4：论文尚未回答的空白（对照「双隔室保生育靶点 + 生殖安全审计 Agent」边界）

1. **只看“在位内膜”，完全排除了“异位病灶（ectopic lesions）”**：
   - HECA 在 Methods 中明确剔除了所有异位病灶样本，因此无法直接回答**同一个候选靶点在“异位病灶（需要抑制/清除）”与“在位分泌期容受内膜（需要保护/修复）”之间的表达方向与功能冲突**——这正是我们「**双隔室保生育靶点**」立项最核心的差异化切入点（需要把 HECA 在位参考图谱与异位病灶数据集如 Tan/Fonseca 异位样本联动建模）。
2. **差异信号微弱且缺乏系统性的“可成药性 + 生殖毒性/致畸性”评估**：
   - 论文 Discussion 明确承认：在位内膜单基因差异倍数（fold change）很微弱，尚未做药物靶点优先级排序，更未评估干预这些通路（如 WNT、IGF、TGFβ、巨噬细胞炎症轴）对**排卵、胚胎着床窗（`dStromal mid` / `Luminal`）、早期蜕膜化及胚胎发育的生殖安全风险**——这正是「**生殖安全审计 Agent**」要补齐的临床转化闭环（结合 Open Targets、生殖毒理/妊娠分级、敲除表型与在位着床窗表达安全边界）。
3. **缺少明确的孕酮抵抗（progesterone resistance）与生育结局分层**：
   - 论文仅做了 rASRM 分期记录，未把内异症患者按“合并合并不孕 vs 有正常生育史”或“孕酮抵抗程度”做因果轨迹拆解；且分泌晚期（n=1）与月经期（n=2）样本量极少。
4. **外源性激素样本被整体剔除，未用于反向推断“非激素保生育”替代靶点**：
   - 临床痛点是现有激素疗法（GnRH 激动剂/拮抗剂、孕激素、口服避孕药）会**避孕/抑制排卵**，不适合有生育需求的患者；HECA 发现了激素组转录组剧变但直接剔除了它，并未利用激素组作为“反面参照”来筛出**不依赖下丘脑–垂体–卵巢轴抑制的非激素保生育靶点**。

---

## 二、本地克隆仓库 `Human-Endometrial-Cell-Atlas_HECA` 代码入口速查

仓库根目录：`/Users/watin/Desktop/Data/Local git repository/Human-Endometrial-Cell-Atlas_HECA`（共 9 个功能目录，全部以 Jupyter Notebook 组织）：

| 模块目录 | 负责任务 | 核心入口文件（推荐优先查看） |
| :--- | :--- | :--- |
| **`main_analysis/`**（39 个 `.ipynb`） | **质控、去双胞、scVI 批次整合、分群与细胞注释**（最核心） | • `rna0_detectDoublets_*.ipynb`（各公开集 Scrublet 双胞检测）<br>• `rna0_denoise_nuclei_decontX.ipynb`（snRNA-seq 去环境 RNA）<br>• `rna1_load_cells_Mareckova.ipynb` / `rna1_load_nuclei_Mareckova_denoised_decontX.ipynb`（载入数据）<br>• `rna2_integration-scVI_cells_all.ipynb`（**全图谱 scVI 整合**）<br>• `rna2_integration-scVI_cells_mesenchymal_clean.ipynb` / `..._epithelial_clean.ipynb`（**基质/上皮亚群精修整合**）<br>• `rna3_clustering_cells_all.ipynb`、`rna3_clustering_cells_mesenchymal_I/II.ipynb`、`rna3_clustering_cells_epithelials_I/II.ipynb`（**分群与 Marker 注释**） |
| **`DCA/`**（13 个 `.ipynb`） | **月经周期与内异症细胞丰度差异（MiloR）** | • `dca2_MILOanalysis_cycleBiasCTRLs_cells_immune.ipynb`（周期丰度变化）<br>• `dca2_MILOanalysis_nuclei_mesenchymal_secretory-Copy1.ipynb` / `..._epithelial_secretory.ipynb` / `..._immune_both.ipynb`（**按增殖/分泌期分层的内异症细胞丰度检验**） |
| **`Endometriosis_degs/`**（6 个 `.ipynb`） | **内异症 vs 对照差异基因分析（limma pseudobulk）** | • `Endometriosis_degs1_prepare_seurat_object_cells.ipynb`<br>• `Endometriosis_degs2_DEGanalysis_cells.ipynb` / `..._nuclei.ipynb`（**3-metacell pseudobulk + `genotype`/`dataset` 协变量**）<br>• `Endometriosis_degs3_buildTable.ipynb`（汇总 DEG 表） |
| **`Endometriosis_fGWAS/`**（4 个 `.ipynb`） | **GWAS 风险位点富集到单细胞类型（fGWAS）** | • `Endometriosis_fGWAS1_prepare_input_matrix.ipynb` → `fGWAS2` → `fGWAS3/4` |
| **`cellphoneDB/`**（6 个文件） | **细胞间通讯（CellPhoneDB v4 + LIANA+）** | • `cpdb3_estimate_DEGs.ipynb` → `cpdb4_prepare_data.ipynb` → `cpdb5_analysis_method3.ipynb`（附 `liana_interactions.pkl`） |
| **`visium/`**（5 个 `.ipynb`） | **空间转录组解卷积（cell2location）** | • `Visium_cell2location_0_prepare_input.ipynb` → `1_predictions.ipynb` → `2_visualize.ipynb` |
| **`tutorials/`**（1 个 `.ipynb`） | **新数据映射到 HECA 参考图谱（scArches）** | • `query_to_ref_mapping.ipynb`（**后续把异位病灶或其他外部数据集投影到 HECA 时直接复用！**） |
| **`demultiplexing/`**（6 个 `.ipynb`） | 混合供体基因型拆分（cellSNP + Vireo） | • `vireo_match_donors_genotyped_main.ipynb` |
| **`utils/`**（5 个文件） | 通用元数据与细胞周期基因表 | • `metadata-donors.csv`、`metadata-libraries.csv`、`S_genes.tsv`、`G2M_genes.tsv`（**可直接参考他们的供体临床表结构**） |

---

## 三、完整 HECA `.h5ad` 实测轮廓统计（Colab 51G `backed='r'` 回填区）

> **文件位置（Google Drive）**：`/content/drive/MyDrive/endo-learning/data/raw/endometriumAtlasV2_cells_with_counts.h5ad`（官方主图谱，体积 14.91 GB / `16,012,377,883` bytes）
> **状态**：待在 Colab 51G 运行 `04_colab_setup_check.ipynb` 末尾新增的 **Step D（`backed='r'` 秒看轮廓）** Cell 后，把输出的维度与分组统计回填至此。

- **矩阵维度（细胞数 × 基因数）**：`待回填`
- **`adata.obs.columns` 关键字段**：`待回填`
- **数据集分布（`dataset` / `study`）**：`待回填`
- **临床疾病分组（内异症 vs 对照）**：`待回填`
- **月经周期分期 & 外源性激素分布**：`待回填`
- **细胞谱系 / 细胞状态分布（Top 15）**：`待回填`
