from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ZHIJI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str
    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    ollama_model: str = "qwen2.5:7b"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_timeout_seconds: float = Field(default=20.0, gt=0)
    llm_daily_quota: int = Field(default=300, ge=0)
    qr_secret: SecretStr
    jwt_secret: SecretStr | None = None
    jwt_expire_minutes: int = Field(default=480, ge=5)
    auth_enforce_writes: bool = True
    admin_reset_token: SecretStr | None = None
    sandbox_auto_reset_hours: float = Field(default=0.0, ge=0)
    redis_url: str | None = None
    cache_ttl_seconds: int = Field(default=600, ge=1)
    rate_limit_enabled: bool = True
    rate_limit_write_per_min: int = Field(default=30, ge=1)
    rate_limit_llm_per_min: int = Field(default=10, ge=1)
    trust_proxy_headers: bool = False
    trusted_proxy_cidrs: list[str] = Field(
        default_factory=lambda: [
            "127.0.0.1/32",
            "::1/128",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
        ]
    )
    seed_data_dir: Path = Path("zhiji-data-v1/generated_data")
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ]
    )
    analysis_debounce_seconds: float = Field(default=2.0, ge=0)
    frontend_dist: Path | None = None
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    ssl_certfile: str | None = None
    ssl_keyfile: str | None = None
    # 接口文档默认关闭：公网部署不暴露 /docs、/redoc、/openapi.json。
    # 本地调试时设 ZHIJI_ENABLE_DOCS=true 打开。
    enable_docs: bool = False

    @property
    def resolved_jwt_secret(self) -> str:
        if self.jwt_secret is not None and self.jwt_secret.get_secret_value():
            return self.jwt_secret.get_secret_value()
        return self.qr_secret.get_secret_value()

    @property
    def resolved_llm_model(self) -> str:
        return (self.llm_model or "").strip() or self.ollama_model


@lru_cache
def get_settings() -> Settings:
    return Settings()
