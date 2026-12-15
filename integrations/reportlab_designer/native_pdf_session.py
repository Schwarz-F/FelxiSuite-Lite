"""Native-ReportLab-PDF document instance API for the Sortware host."""
from .vendor.native_pdf_session import (neu, laden, pdf_bytes, speichern, record_pdf)

__all__ = ('neu', 'laden', 'pdf_bytes', 'speichern', 'record_pdf')
