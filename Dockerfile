FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /bin/uv

WORKDIR /srv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
# Compiled now, because Docling starts anew for each PDF and this user cannot save the compiled files.
RUN uv sync --frozen --no-dev --no-cache --compile-bytecode
# Docling's models, without the variants that are not used.
RUN .venv/bin/docling-tools models download --quiet --output-dir models layout tableformer \
    && rm -rf models/*-onnx models/*/model_artifacts/tableformer/fast /root/.cache
COPY app app

USER nobody
EXPOSE 8100
CMD [".venv/bin/uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8100"]
