from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# services/api/.env, regardless of the directory uvicorn is started from.
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", populate_by_name=True)

    # Object storage: AWS S3 by default. Any S3-compatible service also works
    # (Cloudflare R2, MinIO) by setting s3_endpoint_url.
    files_bucket: str = ""
    # Region of the bucket (e.g. us-east-1). Required for AWS S3, because presigned
    # URLs are signed for one region. Not needed with an endpoint (R2 uses "auto").
    s3_region: str | None = None
    s3_endpoint_url: str | None = None  # unset means AWS S3
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    mongodb_uri: str = ""
    mongodb_db: str = "vaultech"
    # One shared password for the whole app. Leave unset to turn the password gate off.
    app_password: str | None = None
    # Everyone who gets in is this one user, until real accounts exist.
    # DEV_USER_ID is the old name for this setting.
    default_user_id: str = Field(default="owner", validation_alias=AliasChoices("DEFAULT_USER_ID", "DEV_USER_ID"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
