"""Set dummy env before app.config imports (it requires BOT_TOKEN / API key)."""
import os
import tempfile

os.environ.setdefault("BOT_TOKEN", "test:token")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="vibe-tutor-test-"))
