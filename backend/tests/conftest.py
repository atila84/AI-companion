"""Suite-wide test configuration."""

import os

#: A fixed, throwaway Fernet key. Set before anything imports `Settings`, so the
#: suite never depends on a developer's real `MESSAGE_ENCRYPTION_KEYS` and never
#: touches it. Not a secret: it protects nothing.
TEST_ENCRYPTION_KEY = "mxy1vbMuSLPlQvFlT1Q1aSV9eHjMOiw0S9o0dXwHn6k="

os.environ.setdefault("MESSAGE_ENCRYPTION_KEYS", TEST_ENCRYPTION_KEY)

#: Extraction calls a model in the background. Off by default so no test can
#: reach a real provider by accident; tests that cover it inject their own fakes.
os.environ.setdefault("MEMORY_EXTRACTION_ENABLED", "false")
os.environ.setdefault("SESSION_SUMMARY_ENABLED", "false")
#: `Settings` requires a database URL; nothing in the unit suite connects to it. Integration tests override it.
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
