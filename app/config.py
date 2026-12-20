from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://comfy:comfy_secret_change_me@localhost:5432/comfy_forge"
    worker_token: str = "dev-worker-token-change-me"
    admin_username: str = "admin"
    admin_password: str = ""
    storage_backend: str = "auto"  # auto | local | r2
    storage_dir: str = "./data/assets"
    r2_endpoint_url: str = ""
    r2_bucket_name: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_public_base_url: str = ""
    r2_key_prefix: str = "assets"
    job_lease_seconds: int = 60
    reaper_interval_seconds: int = 10
    worker_offline_seconds: int = 45
    default_max_attempts: int = 3

    @property
    def storage_path(self) -> Path:
        path = Path(self.storage_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def r2_configured(self) -> bool:
        return all(
            [
                self.r2_endpoint_url.strip(),
                self.r2_bucket_name.strip(),
                self.r2_access_key_id.strip(),
                self.r2_secret_access_key.strip(),
                self.r2_public_base_url.strip(),
            ]
        )

    @property
    def use_r2(self) -> bool:
        mode = self.storage_backend.strip().lower()
        if mode == "r2":
            return True
        if mode == "local":
            return False
        return self.r2_configured

    @property
    def basic_auth_enabled(self) -> bool:
        return bool(self.admin_password.strip())


settings = Settings()
