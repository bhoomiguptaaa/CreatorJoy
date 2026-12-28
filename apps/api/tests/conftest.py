"""Shared pytest configuration — sets dummy env vars for offline unit tests."""

from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/creatorjoy_test")
os.environ.setdefault("GROQ_API_KEY", "gsk_test_placeholder")
