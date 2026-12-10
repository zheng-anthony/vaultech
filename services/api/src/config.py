from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# services/api/.env, regardless of the directory uvicorn is started from.
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    files_bucket: str = ""
    mongodb_uri: str = ""
    mongodb_db: str = "vaultech"
    # Fixed identity for local development until a real auth provider exists.
    dev_user_id: str | None = None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
