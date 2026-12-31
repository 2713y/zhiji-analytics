from pytest import MonkeyPatch

from backend.app.core.config import Settings


def test_settings_read_environment(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv(
        "ZHIJI_DATABASE_URL",
        "mysql+pymysql://test_user:test_password@db.example:3306/zhiji_test?charset=utf8mb4",
    )
    monkeypatch.setenv("ZHIJI_OLLAMA_BASE_URL", "http://ollama.example:11434/v1")
    monkeypatch.setenv("ZHIJI_OLLAMA_MODEL", "test-model")
    monkeypatch.setenv("ZHIJI_QR_SECRET", "test-secret")
    monkeypatch.setenv("ZHIJI_CORS_ORIGINS", '["http://localhost:4173"]')
    monkeypatch.setenv("ZHIJI_ANALYSIS_DEBOUNCE_SECONDS", "7.5")

    settings = Settings(_env_file=None)

    assert settings.database_url.startswith("mysql+pymysql://test_user:")
    assert settings.ollama_base_url == "http://ollama.example:11434/v1"
    assert settings.ollama_model == "test-model"
    assert settings.qr_secret.get_secret_value() == "test-secret"
    assert settings.cors_origins == ["http://localhost:4173"]
    assert settings.analysis_debounce_seconds == 7.5


def test_settings_defaults_and_required_secrets() -> None:
    assert Settings.model_fields["database_url"].is_required()
    assert Settings.model_fields["qr_secret"].is_required()
    assert Settings.model_fields["ollama_base_url"].default == "http://127.0.0.1:11434/v1"
    assert Settings.model_fields["ollama_model"].default == "qwen2.5:7b"
    assert Settings.model_fields["analysis_debounce_seconds"].default == 2.0
