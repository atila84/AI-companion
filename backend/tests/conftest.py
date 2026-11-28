"""Suite-wide test configuration."""

import os

#: A fixed, throwaway Fernet key. Set before anything imports `Settings`, so the
#: suite never depends on a developer's real `MESSAGE_ENCRYPTION_KEYS` and never
#: touches it. Not a secret: it protects nothing.
TEST_ENCRYPTION_KEY = "mxy1vbMuSLPlQvFlT1Q1aSV9eHjMOiw0S9o0dXwHn6k="

os.environ.setdefault("MESSAGE_ENCRYPTION_KEYS", TEST_ENCRYPTION_KEY)
