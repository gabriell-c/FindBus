from pathlib import Path
import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "default_settings.yaml"


class AppConfig(BaseModel):
    name: str
    version: str
    language: str
    debug: bool


class ScrapingConfig(BaseModel):
    max_concurrent_requests: int
    timeout_seconds: int
    retry_count: int
    backoff_factor: float
    cache_ttl_hours: int
    scrapling_default_level: str


class RulesConfig(BaseModel):
    min_connection_minutes: int
    max_connection_minutes: int
    max_hub_radius_km: int
    max_hub_results: int
    max_route_deviation_factor: float
    min_savings_percentage: float
    min_savings_brl: float


class SourceConfig(BaseModel):
    enabled: bool
    priority: int


class SourcesConfig(BaseModel):
    clickbus: SourceConfig
    buser: SourceConfig
    flixbus: SourceConfig
    queropassagem: SourceConfig
    deonibus: SourceConfig
    buson: SourceConfig
    blablacar: SourceConfig


class Settings(BaseSettings):
    app: AppConfig
    scraping: ScrapingConfig
    rules: RulesConfig
    sources: SourcesConfig

    @classmethod
    def load_from_yaml(cls, yaml_file: Path = CONFIG_PATH) -> "Settings":
        if not yaml_file.exists():
            raise FileNotFoundError(f"Arquivo de configuração não encontrado em: {yaml_file}")
        with open(yaml_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return cls(**data)


settings = Settings.load_from_yaml()
