# Build from the project root: docker build -f server/Dockerfile -t felxisuite-server:local .
# Dockerfile-specific deny-by-default ignore file and explicit COPY statements.
FROM python:3.13-slim
WORKDIR /app
ARG TARGETARCH=amd64
COPY server/requirements.txt /tmp/server-requirements.txt
RUN pip install --no-cache-dir -r /tmp/server-requirements.txt \
    && useradd --system --uid 10001 --create-home sortware
COPY server/*.py server/*.sql /app/server/
# Shared pure payment-definition validation, no desktop/storage dependencies.
COPY core/__init__.py core/payment_terms.py /app/core/
COPY integrations/__init__.py /app/integrations/__init__.py
COPY integrations/reportlab_designer/__init__.py /app/integrations/reportlab_designer/__init__.py
COPY integrations/reportlab_designer/vendor/__init__.py /app/integrations/reportlab_designer/vendor/__init__.py
COPY integrations/reportlab_designer/vendor/sortware_bindings.py /app/integrations/reportlab_designer/vendor/sortware_bindings.py
COPY integrations/reportlab_designer/vendor/document_header.py /app/integrations/reportlab_designer/vendor/document_header.py
COPY integrations/reportlab_designer/vendor/output_formats.py /app/integrations/reportlab_designer/vendor/output_formats.py
COPY integrations/reportlab_designer/vendor/sortware_library.py /app/integrations/reportlab_designer/vendor/sortware_library.py
COPY integrations/reportlab_designer/vendor/din_brief.py /app/integrations/reportlab_designer/vendor/din_brief.py
COPY integrations/reportlab_designer/vendor/app/__init__.py /app/integrations/reportlab_designer/vendor/app/__init__.py
COPY integrations/reportlab_designer/vendor/app/render.py /app/integrations/reportlab_designer/vendor/app/render.py
COPY integrations/reportlab_designer/vendor/app/spec.py /app/integrations/reportlab_designer/vendor/app/spec.py
COPY integrations/reportlab_designer/vendor/app/registry.py /app/integrations/reportlab_designer/vendor/app/registry.py
COPY integrations/reportlab_designer/vendor/app/signature_block.py /app/integrations/reportlab_designer/vendor/app/signature_block.py
COPY documents/__init__.py /app/documents/__init__.py
COPY documents/din_brief.py /app/documents/din_brief.py
COPY --chmod=0555 integrations/aerion_engine/sortware-server-mail-linux-${TARGETARCH} /app/integrations/aerion_engine/sortware-server-mail-linux-${TARGETARCH}
USER sortware
CMD ["python", "-m", "server", "serve"]
