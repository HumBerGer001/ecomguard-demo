from pathlib import Path
import os

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

DATA_DIR = ROOT_DIR / "data"
UPLOAD_DIR = ROOT_DIR / "uploads"
STATIC_DIR = ROOT_DIR / "app" / "static"


class Settings:
    deepseek_api_key: str = os.getenv("DEEPSEEK_API_KEY", "").strip()
    deepseek_base_url: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
    deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
    llm_mode: str = os.getenv("LLM_MODE", "api").strip().lower()
    redis_url: str = os.getenv("REDIS_URL", "").strip()

    @property
    def api_ready(self) -> bool:
        key = self.deepseek_api_key or ""
        if self.llm_mode != "api":
            return False
        if not key:
            return False
        if key.startswith("your_") or "your_deepseek" in key or key.startswith("sk-xxx"):
            return False
        return True

    @property
    def db_path(self) -> str:
        return str(DATA_DIR / "ecomguard.db")


settings = Settings()
