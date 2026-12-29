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
# Which text belongs to each field of a form. From its own address, at the version this Docling expects.
# The mode is also for its folder, which the service must be able to open.
ADD --chmod=755 --checksum=sha256:c892e73474ad722be16c007c92303bbfba87371a223e91eceafdb02e6e1110de \
    https://huggingface.co/docling-project/docling-form-field-classifier/resolve/4f29a8a99a3fe1a549078e354df2dc5ef3c67466/model.npz \
    models/docling-project--docling-form-field-classifier/
COPY app app

USER nobody
EXPOSE 8100
CMD [".venv/bin/uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8100"]
