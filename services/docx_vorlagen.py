"""Compatibility import; Word document dispatch now lives in documents."""
from documents import dispatcher as _impl
globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("__")})
