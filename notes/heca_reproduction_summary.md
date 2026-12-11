---
title: HECA 分泌期在位内膜单细胞全链路复现总结
created: 2026-12-11
stage: 第 2 周收口沉淀（可复用至《10 页换题论证报告》）
source_paper: "Marečková et al., Nature Genetics 56, 1925–1937 (2024)"
tags:
  - HECA
  - 内异症
  - 复现报告
  - 着床窗红线
---

# HECA 分泌期在位内膜全链路复现总结

> **分析范围与方法总览**：基于 *Human Endometrial Cell Atlas*（HECA 单细胞主图谱 `313,527 细胞 × 17,736 基因`，63 名供体），全程使用纯 Python 工具链（`Scanpy` + 自建模块 A 去混杂模块 `src/heca_preprocess.py` + `PyDESeq2` + `GSEApy` + `LIANA+`），完成 **Marker/去混杂验证（`07`）→ 全量自然周期分泌期供体级 Pseudobulk DEG 与敏感性分析（`08`）→ Pre-ranked GSEA/ORA 通路富集与着床窗保护基线（`09`）→ 全量基质–上皮–髓系细胞间通讯对比（`10`）** 四步闭环。

| 复现环节 | 对应 Notebook | 分析规模（自然周期浅表活检） | 核心产出图件 / 数据 |
| :--- | :--- | :--- | :--- |
| **1. Marker 与模块 A 去混杂** | `notebooks/07_heca_markers_and_qc.ipynb` + `src/heca_preprocess.py` | 本地 `mini_heca_10k`（10,000 → 7,464 细胞） | `figs/heca_mini_markers_dotplot.png` |
| **2. 供体级 Pseudobulk DEG** | `notebooks/08_pseudobulk_deg_full.ipynb`（Colab 51G） | 全量分泌期 4 群 `71,855` 细胞（21 名供体） | `figs/heca_full_secretory_4celltypes_volcano.png`、`figs/heca_dStromal_mid_main_vs_pureCE_corr.png` |
| **3. 通路富集 + WOI 基线** | `notebooks/09_pathway_and_woi_baseline.ipynb` | 3 群全量 DEG（12.8k–15.1k 基因）+ 健康对照 `4,359` 细胞 | `figs/heca_secretory_pathways.png`、`data/processed/woi_protective_genes.csv` |
| **4. 细胞间通讯对比** | `notebooks/10_cell_communication_liana.ipynb`（Colab 51G） | 全量分泌期 5 群 `72,843` 细胞（Ctrl 51,325 vs Endo 21,518） | `figs/heca_secretory_ccc_dotplot.png`、`data/processed/heca_secretory_ccc_top.csv` |

---

## 一、成功复现的 HECA 核心结论

### 1. 细胞图谱谱系标志物与外源激素混杂边界（`07`）
在分层抽样 `mini_heca_10k.h5ad` 中，论文 Fig. 2–3 定义的 11 个关键基质/上皮/激素亚群全部清晰区分：增殖期基质 `eStromal`（`MMP11`, `FOXL2`）→ 分泌早期 `dStromal_early`（`PLCL1`, `CFD`）→ 着床窗核心 `dStromal_mid`（`DKK1`, `IL15`, `SCARA5`）→ 晚期 `dStromal_late`（`LEFTY2`, `SMAD7`）；上皮谱系从基底层 `SOX9_basalis`（`SOX9`, `CDH2`）过渡到分泌期 `Glandular_secretory`（`PAEP`, `DPP4`, `GPX3`）与 `Luminal`（`LEFTY1`, `PTGS1`）。同时验证外源激素群 `eHormones`/`sHormones` 显著偏离自然周期转录状态，全量数据中激素用药占 16.9%（52,951 细胞），印证模块 A 硬剔除 `Binary Stage != "Hormones"` 与限定 `Biopsy_type == "Superficial_Eutopic"` 的必要性。

![HECA 核心谱系与周期 Marker 气泡图](../figs/heca_mini_markers_dotplot.png)

### 2. 全量自然周期分泌期供体级 Pseudobulk DEG 与论文 Fig. 5 验真（`08`）
应用模块 A 主分析口径过滤后，全量 313,527 细胞收敛至自然分泌期浅表活检 `143,236` 细胞（21 名独立供体），精准载入 4 个着床窗亚群（`71,855` 细胞）并按 `genotype` 汇总原始 counts，建立批次校正负二项模型 `~ dataset + Group`：
- **三群跑通、一群受限**：`dStromal_mid`（20 供体：Ctrl 13 / Endo 7，15,095 基因，`p<0.05`: 1,989，`padj<0.05`: 1）、`dStromal_early`（18 供体：12/6，13,865 基因，`padj<0.05`: 1,902［↑908/↓994］）、`Glandular_secretory`（10 供体：6/4，12,793 基因，`padj<0.05`: 89［↑86/↓3］）；`Luminal` 因内异症仅 1 名供体满足 `≥20` 细胞门槛按规范跳过。
- **论文 Fig. 5 核心基因方向核对（`dStromal_mid`）**：
  - **高度复现**：**`DKK1↓`**（`log2FC = -2.31, p = 0.0032`）、**`GREB1↑`**（`+1.12, p = 0.0130`；在 `dStromal_early` 达 `padj = 0.0459`）、**`IGF1↑`**（`+0.75`，呈上调趋势，且在下游细胞通讯中显著增强）；同时蜕膜/分泌维持基因 `PRL`（`-1.65, p = 0.0485`）与 `CFD`（`-1.69, p = 0.0434`）下调。
  - **方法学差异如实记录**：`IGF2` 在本轮 `PyDESeq2 (~ dataset + Group)` 供体级模型中呈正向偏移（`dStromal_mid` `+0.90, p = 0.287`；`dStromal_early` `+2.63, padj = 0.0006`），与原论文 `limma` 3-metacell 模型报道的 `IGF2↓` 方向不一致；提示在位内膜单基因效应温和、对聚合粒度与批次校正模型敏感，不宜仅凭单个基因做靶点决策。

![全量自然周期分泌期 4 亚群 Pseudobulk 火山图](../figs/heca_full_secretory_4celltypes_volcano.png)

### 3. 通路层面的跨亚群共识：腺上皮炎症/WNT/雌激素激活 vs 基质代谢受抑（`09`）
由于 `dStromal_mid` 单基因 `padj < 0.05` 仅 1 个，我们以不依赖硬阈值的 **Pre-ranked GSEA**（按 Wald `stat` 全基因组排序，覆盖 `GO BP 2025` / `Reactome 2024` / `KEGG 2021` / `MSigDB Hallmark 2020`）为主力，并以 **ORA（`gp.enrichr`）** 交叉印证：
- **`Glandular_secretory`（576 条 `FDR < 0.05`，↑409/↓167）**：最清晰地呈现内异症经典病理特征——**`TNF-alpha Signaling via NF-kB`**（`NES = +2.87, FDR = 0`）、**`Inflammatory Response`**（`NES = +2.48`；ORA 同步检出 `Adj P = 0.018`）、**血管内皮细胞迁移**（`NES = +2.30`）、**`Estrogen Response Early`**（`NES = +1.83, FDR = 0.0008`）及 **`Wnt-beta Catenin Signaling`**（`NES = +1.75, FDR = 0.002`）全面上调。
- **`dStromal_mid`（507 条 `FDR < 0.05`）与 `dStromal_early`（515 条 `FDR < 0.05`）**：**`Degradation of Beta-Catenin by the Destruction Complex`** 显著下调（`NES = -2.14 / -2.26`，从机制上呼应 `DKK1↓` 引起的 WNT 脱抑制），**类固醇激素代谢**（`NES = -1.80, FDR = 0.0088`）与 **HSP90 激素受体伴侣周期** 下调，同时伴随 ECM 胶原三聚化上调。
- **审慎备注**：三个亚群的负向 Top 通路均集中于核糖体翻译与线粒体氧化磷酸化（`NES ≈ -3.0 ~ -3.5`；`dStromal_early` ORA 同步验证 `Translation Adj P = 1.6e-17`）。单细胞数据中核糖体/线粒体整体偏移部分可能受解离应激或队列批次残留影响，后续靶点筛选中不将其直接作为疾病特异性药物靶标。

![全量分泌期 3 个核心亚群 Pre-ranked GSEA 通路气泡图](../figs/heca_secretory_pathways.png)

### 4. 全量 72,843 细胞间通讯重编程（`10`，`LIANA+ 1.10.0`, `N_PERMS = 1000`）
在全量自然分泌期 5 个核心亚群（`dStromal_early` 14,610、`dStromal_mid` 38,982、`Luminal` 10,096、`Glandular_secretory` 8,167、`Immune_Myeloid` 988；合计 Ctrl `51,325` vs Endo `21,518` 细胞）中，内异症组显著特异通讯对总量较对照组激增逾倍（**1,913 对 vs 824 对**，`specificity_rank < 0.05 & cellphone_pvals < 0.05`），揭示 4 条核心信号重编程：
1. **WNT 信号向分泌腺上皮异常扩张**：`dStromal_mid / dStromal_early -> Glandular_secretory` 的 **`WNT5A -> FZD6`**（`0.30 -> 0.46`）与 **`WNT5A -> PTPRK`**（`0.49 -> 0.58`）在内异症中新获/增强，直接连接了前述 `DKK1↓` 与腺上皮 WNT 通路激活。
2. **`IGF1` 旁分泌轴全面增强**：`dStromal_early` 向 `Glandular_secretory` / `Luminal` / `dStromal_mid` 发出的 **`IGF1 -> IGF1R / INSR / ITGA6_ITGB4`** 全面上调，呼应论文 Fig. 5 `IGF1↑`。
3. **腔上皮 → 基质对话“生理锁丢失、纤维黏附轴接管”**：正常对照组 `Luminal -> dStromal_mid` 的 **`LEFTY1 -> ACVR1B / ACVR2A`** 在内异症中**完全丢失**（`0.75 -> NaN`），取而代之的是高强度 **`SPP1 -> ITGAV_ITGB1 / ITGA5_ITGB1 / ITGAV_ITGB5 / CD44`**（骨桥蛋白黏附/纤维化轴）与 **`CP -> SLC40A1`**（铁代谢转运轴）。
4. **髓系炎症消解轴受损 & IL-15 反式呈递机制验证**：对照组 `Immune_Myeloid -> Glandular_secretory` 活跃的趋化因子清除轴 **`CCL3 / CCL4 -> ACKR2`** 在内异症中丢失，与腺上皮 NF-κB 炎症激活相互印证；实验 B 进一步证实全量数据中 `dStromal_mid` 同时高表达 `IL15`（55.5%）与 `IL15RA`（27.2%），而 `Immune_Lymphoid`（含 uNK）高表达 `IL2RB`（58.2%）与 `IL2RG`（62.8%），揭示了标准三聚体复合物数据库会漏检的经典 **IL-15 反式呈递** 盲区。

![全量 HECA 分泌期基质-上皮-髓系细胞通讯对比气泡图](../figs/heca_secretory_ccc_dotplot.png)

---

## 二、纯 `C` vs `E` 敏感性分析：剥离肌瘤/腺肌症后浮现的更稳健信号

全量 HECA 元数据摸底显示，内异症样本中有约 3.3 万细胞合并子宫肌瘤（`E+F`）或腺肌症（`E+A`, `E+A+F`）。为检验主分析结论是否被良性合并症污染，我们在 `dStromal_mid` 上构建了严格排除合并症的 **纯 `C` vs `E` 敏感性口径**（`31,130` 细胞，18 供体：Ctrl 13 vs 纯 Endo 5），在基因层与通路层进行双维度交叉核验：

![dStromal_mid 主分析与纯 C vs E 敏感性口径效应量相关性图](../figs/heca_dStromal_mid_main_vs_pureCE_corr.png)

### 1. 宏观高度一致，且通路层稳健性高于单基因层
- **单基因层（14,819 共同检验基因）**：两套口径 `log2FoldChange` 的 Pearson `r = 0.9720`、Spearman `ρ = 0.9746`，Wald `stat` Pearson `r = 0.9803`，Top 50 最显著基因重叠 **25 / 50（50.0%）**；
- **通路层（3,659 共同 GSEA 通路）**：两套口径 `NES` 的 Pearson `r = 0.9552`、Spearman `ρ = 0.9753`，Top 50 显著通路重叠跃升至 **42 / 50（84.0%）**——证明将单基因整合到通路层后再对接下游靶点/药物排序，对临床合并症扰动的抗噪能力显著更强。

### 2. 剥离合并症后，核心病理与着床窗受损信号反而全面锐化
剔除仅 2 名合并肌瘤/腺肌症供体后，尽管样本量略降，**论文核心基因与蜕膜功能基因的效应量及统计显著性非但未减弱，反而一致增强**，并浮现出 4 个跨口径、跨基质亚群（在 `dStromal_early` 同样显著）的超高稳健基因：

| 基因 | 生物学角色 | 主口径 `dStromal_mid`（`LFC` / `p` / `padj`） | 纯 `C` vs `E` `dStromal_mid`（`LFC` / `p` / `padj`） | `dStromal_early` 印证 | 稳健性解读 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`HSPA2`** | 热休克伴侣/蛋白稳态 | `-1.82` / `1.3e-6` / **`0.0197`** | `-1.85` / `7.4e-6` / **`0.0363`** | `-2.21`（`padj=1.8e-5`） | 唯一双口径均过 `padj<0.05` 且跨早/中基质的超稳健下调信号 |
| **`CES1`** | 羧酸酯酶 1（脂质/类固醇代谢） | `-2.90` / `8.9e-5` / `0.192` | **`-3.53`** / `7.5e-7` / **`0.0112`** | `-3.32`（`padj=0.020`） | 剥离合并症后跃居全基因组第 1 显著，提示纯内异症代谢障碍 |
| **`RPRM`** | p53 下游 G2/M 细胞周期阻滞 | `-3.20` / `0.0055` / `0.255` | **`-4.08`** / `3.6e-6` / **`0.0267`** | `-2.91`（`p=0.022`） | 下调与 GSEA `G2-M Checkpoint` / `Mitotic Spindle` 上调高度一致 |
| **`FBLN1`** | 细胞外基质纤维蛋白-1 | `-1.23` / `0.0006` / `0.233` | `-1.47` / `1.6e-5` / `0.0598` | `-1.32`（`padj=0.015`） | 跨亚群一致的 ECM 结构蛋白丢失 |
| **`DKK1`** | WNT 抑制剂（论文核心） | `-2.31` / `0.0032` / `0.255` | **`-2.80`** / **`0.0005`** / `0.178` | `-2.11`（`p=0.045`） | 剔除合并症后下调幅度加深、p 值锐化 6 倍 |
| **`GREB1`** | 雌激素响应靶基因（论文核心） | `+1.12` / `0.0130` / `0.294` | **`+1.38`** / **`0.0010`** / `0.185` | `+1.00`（`padj=0.046`） | 剔除合并症后上调显著性提升 13 倍 |
| **`CFD` / `PRL` / `IL15`** | 成熟蜕膜免疫与功能标志 | `CFD -1.69 (p=0.043)`<br>`PRL -1.65 (p=0.049)`<br>`IL15 -0.89 (p=0.144)` | **`CFD -2.47 (p=0.0013)`**<br>**`PRL -2.49 (p=0.0028)`**<br>**`IL15 -1.26 (p=0.0431)`** | 方向一致下调 | 纯内异症患者蜕膜化功能受损更集中、无合并症稀释噪声 |

---

## 三、未来靶点筛选与药物重定位必须避开的「分泌期着床窗红线」

为对接本课题核心立项边界——**「双隔室保生育靶点 + 模块 A 负向惩罚约束 + 生殖安全审计 Agent」**，我们基于健康对照组 `Ctrl_Superficial`（4,359 细胞）执行同谱系分泌期 vs 增殖期筛选（`pct_secretory ≥ 25%`、`log2FC ≥ 1.5`、`padj < 0.01`），补齐了周四因内异症供体不足跳过的 `Luminal` 亚群，产出第一版保护基线 `data/processed/woi_protective_genes.csv`（**964 条记录 / 822 个独立基因**：`dStromal_mid` 162、`Luminal` 327、`Glandular_secretory` 475；14/14 文献锚定 Tier 1 核心基因全部命中）。

### 1. 基因级红线清单（严禁药物/靶点抑制的分级规则）

| 风险等级 | 判定逻辑 | 核心代表基因（正常分泌期表达比例 / 相对增殖期 `log2FC`） | 未来模块 A 惩罚与审计策略 |
| :--- | :--- | :--- | :--- |
| **一级红线（双重禁区）**<br>正常着床必需 **且** 内异症已受损 | 健康 WOI 高开启 + 全量内异症 DEG 呈下调趋势 | • **`DKK1`**（`dStromal_mid` 72.2%, `+6.64`; Endo `-2.31/-2.80`）<br>• **`CFD`**（`dStromal_mid` 91.3%, `+5.60`; Endo `-1.69/-2.47`）<br>• **`IL15`**（`dStromal_mid` 54.9%, `+2.71`; pureCE `-1.26`）<br>• **`PAEP`**（`Glandular_sec` 100%, `+9.77`; `dStromal_mid` 45.6%）<br>• **`GPX3`**（`Glandular_sec` 100%, `+7.20`）、**`C3`**（47.0%）、**`SCARA5`**（36.1%） | **最高权重负向惩罚**：任何在药物扰动库（LINCS/CMap）中显著下调该组基因的候选药直接一票否决；反之能逆转修复 `DKK1`/`CFD`/`IL15` 者予以加分 |
| **二级保护区（着床窗开关）**<br>健康分泌期特异高开启 | 维持腔上皮黏附、腺上皮分泌与蜕膜转录程序 | • 腔上皮 `Luminal`：**`LEFTY1`**（81.0%, `+8.50`）、**`PTGS1`**（88.5%, `+5.65`，前列腺素/胚胎黏附必需）、**`LGR5`**（70.0%, `+3.83`）<br>• 腺上皮 `Glandular_sec`：**`DPP4`**（89.1%, `+8.08`）、**`FOXO1`**（87.9%, `+2.89`）、**`SCGB2A2`**（32.3%, `+3.60`）<br>• 基质 `dStromal_mid`：**`PLCL1`**（49.2%, `+4.06`） | **中权重负向惩罚 + 机制审计**：例如直接抑制 `PTGS1`（非选择性 COX-1/NSAIDs 类）在着床窗期存在明确胚胎着床抑制风险，需由安全审计 Agent 标红提示暴露时窗 |
| **广谱数据驱动基线** | 822 个独立基因中的其余 Tier 2 基因 | 涵盖基质、腔上皮、腺上皮分泌期特异维持程序 | 作为药物扰动基因集 GSEA 负向打分背景，监测候选药是否引发全基因组级别的“去分泌化/增殖化倒退” |

### 2. 通讯轴级红线 vs 潜在病理干预方向

| 类别 | 细胞方向与配体–受体轴 | 生物学意义与课题定位 |
| :--- | :--- | :--- |
| **必须避开（不可阻断的生理着床轴）** | `dStromal_mid -> Luminal`（**`DKK1 -> LRP5`**） | 正常分泌期抑制上皮过度 WNT 增殖、打开容受窗口的关键刹车 |
| **必须避开（不可阻断的生理着床轴）** | `Luminal -> dStromal_mid`（**`LEFTY1 -> ACVR1B / ACVR2A`**） | 腔上皮向蜕膜基质传递时空节律信号；内异症中已丢失，严禁药物进一步干扰 |
| **必须避开（不可阻断的生理着床轴）** | `dStromal_mid (IL15/IL15RA) -> uNK (IL2RB/IL2RG)` | 维持母胎界面免疫耐受与螺旋动脉重塑的反式呈递轴（不可被免疫抑制靶点误伤） |
| **必须避开（不可阻断的生理着床轴）** | `Immune_Myeloid -> Glandular_sec`（**`CCL3/CCL4 -> ACKR2`**） | 非典型趋化因子清除受体介导的局部炎症消解稳态 |
| **优先探索（潜在病理干预方向）** | 腺上皮 **`TNF-α / NF-κB`** 炎症轴；基质→腺上皮异常 **`WNT5A -> FZD6/PTPRK`**；`dStromal_early` **`IGF1 -> IGF1R`**；`Luminal -> dStromal_mid` 异常 **`SPP1 -> 整合素/CD44`** | 在内异症分泌期显著增强或新获，且不依赖抑制排卵的全身性低雌激素方案；**但最终是否可成药，必须等待第 3 周叠加“异位病灶单细胞数据”完成双隔室同向验真** |

---

### 局限性与下周衔接（第 3 周）
1. **单隔室边界**：HECA 仅包含**在位内膜**，尚未涵盖**异位病灶（ectopic lesions）**与卵巢颗粒细胞/卵母细胞数据；单靠在位内膜无法判断候选靶点对异位病灶的清除效力。
2. **下步动作**：立刻调研并接入公开异位病灶单细胞数据（`Tan et al., Nat Cell Biol 2022` / `Fonseca et al., Nat Genet 2023`），并结合本周产出的真实分泌期 DEG 与 `woi_protective_genes.csv` 跑通**纯 Python 疾病–药物表达反转打分（复现 UCSF Sirota 思路）+ Open Targets / ChEMBL / PubMed / ClinicalTrials 四库安全审计接口**。
