# endo-learning 项目级 Agent 协作规则

本文件在 `endo-learning` 仓库下的**每一次对话中都会自动加载生效**，无需用户重复说明。

## 1. 口令「下好了」/「同步 Colab」自动处理流

由于 Colab 网页端直推 GitHub 偶尔会触发 OAuth 授权失败，本项目采用**本地下载 + Agent 一键同步**作为标准工作流。

当用户发出 **「下好了」**、**「同步 Colab」**、**「同步 05」** 等简短指令时，自动执行以下动作（不要反问步骤）：

1. **自动扫描 `~/Downloads/` 最近修改的文件**（优先匹配最近 30 分钟内修改、且属于本项目的 `.ipynb` 或 `.h5ad` 文件；若用户带了编号如 `05`，则精准匹配该编号）：
   - **如果是 `.ipynb` 文件**（文件名可兼容浏览器自动加的 `(1)` 后缀，归档时还原为原文件名）：
     1. 检查 Notebook 合法性，统计代码格数与带输出的格数；
     2. 覆盖复制到 `notebooks/<原文件名>`；
     3. 自动执行 `git add notebooks/<原文件名>`、`git commit -m "Sync Colab outputs for <原文件名>"` 并 `git push`；
     4. 回报文件大小、带输出格数与 commit ID，并提醒用户在 IDE 中关闭未保存旧标签页后重新打开以刷新视图。
   - **如果是 `.h5ad` / `.csv` 等数据文件**（如 `mini_heca_10k.h5ad`）：
     1. 复制/移动到 `data/processed/<原文件名>`；
     2. **严禁 `git add` 入库**（必须保持 `.gitignore` 拦截）；
     3. 打印文件体积（MB/GB）确认完整。
2. **多文件同时下载时**（例如同时下了 `05_make_mini_heca.ipynb` 和 `mini_heca_10k.h5ad`）：一次性全部处理完并汇总汇报。
3. **成本提醒**：每次同步完顺手提醒用户确认 Colab 已执行 `Runtime → Disconnect and delete runtime`。

## 2. 本项目通用约定

- **代码注释风格**：面向零基础生信学习者，新建或大幅修改 Notebook 代码格时，在每行代码上方用简明中文注释说明该行作用及**首次出现**的命令/参数含义（同一 Notebook 内前面已解释过的命令不重复赘述）。
- **双端分工**：重型 `.h5ad` 永久存在 5 TB Google Drive（`/content/drive/MyDrive/endo-learning/`），代码与小图留在本机走 Git/GitHub；本地 Mac（16 GB）仅处理 `mini_heca_10k.h5ad` 等 ≤1 万细胞极小样本与 API 脚本。
