# ============================================================
# EndoSafe-Agent v0.5.0 Production Lightweight Container
# Installs core Agent + FastMCP + LangGraph + [web] + pytest
# WITHOUT heavy single-cell [bio] stack (scanpy/pydeseq2/liana).
# Secrets (.env) and frozen snapshots (data/) are NEVER copied
# into image layers — inject them at runtime via docker-compose.
# ============================================================
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_COMPILE_BYTECODE=1 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_HEADLESS=true

WORKDIR /app

# Install uv for fast, reproducible wheel installation
RUN pip install --no-cache-dir uv

# Copy packaging metadata & source code first for clean layer caching
COPY pyproject.toml README.md .env.example ./
COPY .streamlit/ ./.streamlit/
COPY src/ ./src/
COPY app/ ./app/
COPY benchmarks/ ./benchmarks/
COPY figs/ ./figs/
COPY scripts/ ./scripts/
COPY tests/ ./tests/

# Install lightweight editable package with [web] UI + pytest (no heavy [bio] stack)
RUN uv pip install --system --no-cache -e ".[web]" "pytest>=8.0.0"

# Ensure mount target directories exist inside the container
RUN mkdir -p /app/data /app/output

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"

# Default entrypoint launches the 3-Tab Streamlit Web Demo;
# override CMD to run `pytest -q`, `endosafe --help`, or `python -m src.mcp_server.server`.
CMD ["streamlit", "run", "app/streamlit_app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]
