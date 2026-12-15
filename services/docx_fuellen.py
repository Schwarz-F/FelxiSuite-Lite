"""Compatibility import; DOCX placeholder filling now lives in documents."""
from documents import fill as _impl
globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("__")})
