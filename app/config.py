from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://comfy:comfy_secret_change_me@localhost:5432/comfy_forge"
    worker_token: str = "dev-worker-token-change-me"
    storage_dir: str = "./data/assets"
    job_lease_seconds: int = 60
    reaper_interval_seconds: int = 10
    worker_offline_seconds: int = 45
    default_max_attempts: int = 3

    @property
    def storage_path(self) -> Path:
        path = Path(self.storage_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()
