"""Compatibility import; built-in DOCX layouts now live in documents."""
from documents import native as _impl
globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("__")})
