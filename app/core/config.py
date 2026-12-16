from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "SmartMeet"
    app_env: str = "development"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    mcp_host: str = "0.0.0.0"
    mcp_port: int = 8001
    database_url: str = "sqlite:///./smartmeet.db"
    log_level: str = "INFO"

    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str = "gpt-4o-mini"

    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 60

    mcp_server_url: str = "http://localhost:8001/sse"
    mcp_mode: str = "local"  # local | remote
    mcp_timeout_seconds: float = 10.0
    mcp_api_key: str = ""
    agent_use_llm: bool = False
    agent_llm_timeout_seconds: float = 15.0

    max_duration_minutes: int = 480
    max_request_bytes: int = 1_000_000
    rate_limit_requests: int = 120
    rate_limit_window_seconds: int = 60

    cors_origins: list[str] = ["*"]

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
