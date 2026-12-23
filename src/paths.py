"""项目路径统一入口。

为什么要单独一个模块：notebook 的 cwd 是 notebooks/，脚本的 cwd 可能是根目录，
硬写 "data/xxx.csv" 会在不同运行方式下找不到文件。这里以 .venv 所在目录为锚点。
"""

from pathlib import Path

def project_root() -> Path:
    """优先以源码仓库根目录（含 pyproject.toml / .venv / benchmarks）为锚点，兼容任意工作目录 CLI 与 Docker 容器。"""
    pkg_root = Path(__file__).resolve().parent.parent
    if (
        (pkg_root / "pyproject.toml").is_file()
        or (pkg_root / ".venv").is_dir()
        or (pkg_root / "benchmarks").is_dir()
    ):
        return pkg_root
    for p in [Path.cwd(), *Path.cwd().parents]:
        if (p / "pyproject.toml").is_file() or (p / ".venv").is_dir():
            return p
    return Path.cwd()


ROOT = project_root()
DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
NOTEBOOKS = ROOT / "notebooks"
NOTES = ROOT / "notes"
FIGS = ROOT / "figs"
OUTPUT = ROOT / "output"

ALL_DIRS = [DATA, RAW, PROCESSED, NOTEBOOKS, NOTES, FIGS, OUTPUT]


def ensure_dirs() -> None:
    """确保所有项目目录存在（幂等）。"""
    for d in ALL_DIRS:
        d.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    ensure_dirs()
    for name in ["ROOT", "DATA", "RAW", "PROCESSED", "NOTEBOOKS", "NOTES", "FIGS", "OUTPUT"]:
        print(f"{name:<10} {globals()[name]}")
