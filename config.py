import os
from dotenv import load_dotenv

load_dotenv()

POSTGRES_DSN      = os.environ.get("POSTGRES_DSN", "postgresql://user:pass@localhost:5432/smart_routing")
OPENAI_API_KEY    = os.environ.get("OPENAI_API_KEY", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

EMBED_MODEL = "text-embedding-3-small"
EMBED_DIM   = 1536
TOP_K       = 3

AUTO_APPROVE_THRESHOLD = 0.82
