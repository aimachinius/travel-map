from pathlib import Path
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[2]
_INSECURE_DEFAULT_SECRETS = {
    "",
    "foodspot_dev_secret_key_change_in_production_2026",
    "change_me_generate_a_strong_random_secret_key",
    "secret",
}


class Settings(BaseSettings):
    APP_NAME: str = "Food Spot API"
    APP_ENV: str = "development"

    # Database configuration
    DB_USER: str = "postgres"
    DB_PASSWORD: str = "postgres"
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 5432
    DB_NAME: str = "foodspot_db"

    # Security & JWT
    JWT_SECRET_KEY: str = "foodspot_dev_secret_key_change_in_production_2026"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Redis Queue & Cache
    REDIS_URL: str = "redis://127.0.0.1:6379/0"

    # External AI Service (Module 1: OCR + STT)
    AI_SERVER_EXTRACT_URL: str = "http://mock-ai:8001/api/v1/extract"
    AI_REQUEST_TIMEOUT: int = 180

    # External AI Service (Module 2: Open-Set Visual Place Recognition - VPR)
    VPR_SERVICE_URL: str = ""
    VPR_TIMEOUT_SECONDS: int = 120

    # CORS & Feature Flags
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8081,http://127.0.0.1:8081"
    ENABLE_BACKGROUND_DISCOVERY: bool = False

    # ArcGIS Geocoding Service
    ARCGIS_GEOCODE_URL: str = "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates"
    ARCGIS_REVERSE_GEOCODE_URL: str = "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/reverseGeocode"

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.APP_ENV.lower() == "production":
            if self.JWT_SECRET_KEY.strip() in _INSECURE_DEFAULT_SECRETS or len(self.JWT_SECRET_KEY.strip()) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY không an toàn cho môi trường production (yêu cầu chuỗi ngẫu nhiên >= 32 ký tự)."
                )
            if self.DB_PASSWORD.strip() in {"", "postgres", "change_me_db_password"}:
                raise ValueError("DB_PASSWORD không được để mặc định trong môi trường production.")
        return self

    @property
    def database_url(self) -> str:
        return f"postgresql+psycopg://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()