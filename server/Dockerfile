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
COPY core/__init__.py core/payment_terms.py core/customer_contact_fields.py core/customer_property_fields.py core/cash_float_profiles.py core/cash_shortcut_profiles.py core/contract_clause_fields.py core/contract_draft_fields.py core/vertragsangaben.py core/cash_lifecycle_candidate.py core/travel_draft_fields.py core/travel_contract_draft_fields.py core/travel_contract_invoice_fields.py core/reiseoptionen.py core/reisezusatzleistungen.py core/reisegesamtpreis.py core/reisevergleich.py core/reiseplanung.py core/reisevertrag_formular.py core/cash_cart_prepare.py core/cash_cart_snapshot.py core/cash_checkout_candidate.py core/cash_sale_preparation.py core/cash_tender_preview.py core/invoice_settlement_candidate.py core/creditor_invoice_fields.py core/travel_provider_lists.py core/reise_anbieter.py core/mail_compose_draft.py core/mail_compose_send.py core/inventory_count_preview.py core/inventory_custom_reports.py core/travel_mail_response.py core/invoice_draft_deposits.py /app/core/
COPY services/vertragsklauseln.py /app/services/vertragsklauseln.py
COPY integrations/__init__.py /app/integrations/__init__.py
COPY integrations/reportlab_designer/__init__.py /app/integrations/reportlab_designer/__init__.py
COPY integrations/reportlab_designer/vendor/__init__.py /app/integrations/reportlab_designer/vendor/__init__.py
COPY integrations/reportlab_designer/vendor/sortware_bindings.py /app/integrations/reportlab_designer/vendor/sortware_bindings.py
COPY integrations/reportlab_designer/vendor/vertrags_demo.py /app/integrations/reportlab_designer/vendor/vertrags_demo.py
COPY integrations/reportlab_designer/vendor/word_bindings.py /app/integrations/reportlab_designer/vendor/word_bindings.py
COPY integrations/reportlab_designer/vendor/issuer.py /app/integrations/reportlab_designer/vendor/issuer.py
COPY integrations/reportlab_designer/vendor/document_header.py /app/integrations/reportlab_designer/vendor/document_header.py
COPY integrations/reportlab_designer/vendor/output_formats.py /app/integrations/reportlab_designer/vendor/output_formats.py
COPY integrations/reportlab_designer/vendor/sortware_library.py /app/integrations/reportlab_designer/vendor/sortware_library.py
COPY integrations/reportlab_designer/vendor/din_brief.py /app/integrations/reportlab_designer/vendor/din_brief.py
COPY integrations/reportlab_designer/vendor/app/__init__.py /app/integrations/reportlab_designer/vendor/app/__init__.py
COPY integrations/reportlab_designer/vendor/app/render.py /app/integrations/reportlab_designer/vendor/app/render.py
COPY integrations/reportlab_designer/vendor/app/spec.py /app/integrations/reportlab_designer/vendor/app/spec.py
COPY integrations/reportlab_designer/vendor/app/registry.py /app/integrations/reportlab_designer/vendor/app/registry.py
COPY integrations/reportlab_designer/vendor/app/signature_block.py /app/integrations/reportlab_designer/vendor/app/signature_block.py
COPY pdfs/__init__.py pdfs/reisevergleich.py /app/pdfs/
COPY documents/__init__.py /app/documents/__init__.py
COPY documents/din_brief.py /app/documents/din_brief.py
COPY --chmod=0555 integrations/aerion_engine/sortware-server-mail-linux-${TARGETARCH} /app/integrations/aerion_engine/sortware-server-mail-linux-${TARGETARCH}
USER sortware
CMD ["python", "-m", "server", "serve"]
