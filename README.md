# endo-learning

内异症（Endometriosis）单细胞 + AI 课题的**编程学习仓库**。
配套计划：Obsidian `课题和职业规划/周计划.md`、`[[内异症AI课题与职业发展规划（2026-2030）]]`。

定位：从 R / Seurat 迁移到 Python / Scanpy，第 1 周打地基，第 2 周起进入 HECA 数据实战。

---

## 环境

| 项 | 值 |
|---|---|
| Python | 3.11.18（`uv` 创建，位于 `.venv/`） |
| 包管理 | `uv` |
| 编辑器 | VS Code + Jupyter 扩展 |

### 首次使用（换机器 / 重装）

```bash
cd endo-learning
uv venv --python 3.11
source .venv/bin/activate

uv pip install jupyter ipykernel pandas numpy matplotlib seaborn \
               scanpy anndata leidenalg requests
```

### 每次开工

```bash
cd endo-learning
source .venv/bin/activate      # 激活后命令行前面会出现 (.venv)
code .                          # 打开 VS Code，notebook 右上角内核选 .venv (3.11.18)
```

> **内核选错是 `ModuleNotFoundError` 的头号原因**。不确定时先跑 `notebooks/00_env_check.ipynb`，它会打印 `sys.executable` 并判定是否指向本项目 `.venv`。

---

## 目录结构

```
endo-learning/
├── data/            # 数据（不入 Git）
│   ├── raw/         #   原始文件，只读，不回写
│   └── processed/   #   清洗 / 抽样后的中间文件
├── notebooks/       # Jupyter 笔记本，按序号排列
├── src/             # 可复用代码（从 notebook 沉淀下来的函数/模块）
├── scripts/         # 一次性脚本（下载、批量转换等）
├── notes/           # 阅读笔记与图表输出
├── figs/            # 正式图件
├── output/          # 运行产物（不入 Git）
├── .gitignore
└── README.md
```

---

## Notebook 索引

| 文件 | 内容 | 状态 |
|---|---|---|
| `00_env_check.ipynb` | 环境自检：内核 / 核心库 / 目录 / scanpy 冒烟测试 | ✅ 6/6 PASS |
| `01_python_basics.ipynb` | R → Python 语法速通（索引、容器、控制流、函数） | 周三 |
| `02_pandas_plotting.ipynb` | pandas 表格清洗 + matplotlib / seaborn 绘图 | 周四 |
| `03_scanpy_quickstart.ipynb` | AnnData 结构 + pbmc3k 最小单细胞全流程 | 周五 |
| `04_api_warmup.ipynb` | Open Targets / PubMed API 热身（余力加餐） | 周日 |

---

## 工作约定

1. **数据不进仓库。** `.gitignore` 已屏蔽 `data/`、`*.h5ad`、`*.csv`、`.venv/`、`__pycache__/`、`.ipynb_checkpoints/`。提交前跑 `git status` 看一眼。
2. **每次有效工作后提交一次。** 提交信息写清楚「做了什么」，不写 `update`。
3. **`data/raw/` 只读。** 所有清洗结果写到 `data/processed/`。
4. **notebook 大输出清理后再提交。** 图片存 `figs/` 或 `notes/`，不要在 ipynb 里留几 MB 的 base64。

---

## 参考

- HECA 论文：Marečková et al., *Nature Genetics* 2024 —— Human Endometrial Cell Atlas
- HECA 代码：<https://github.com/ventolab/Human-Endometrial-Cell-Atlas_HECA>
- 图谱门户：<https://www.reproductivecellatlas.org/>
- Scanpy 文档：<https://scanpy.readthedocs.io/>

---

_首次建立：2026-12-01（第 1 周 周二）_
