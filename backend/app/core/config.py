from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = REPO_ROOT / ".env"


class Settings(BaseSettings):
    """Configuración leída de variables de entorno y del `.env` de la raíz."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Tax con Fe API"
    # ENV=development permite usar la contraseña de seed de desarrollo.
    environment: str = Field(
        default="",
        validation_alias=AliasChoices("ENV", "ENVIRONMENT"),
    )
    seed_password: str = ""
    debug: bool = False

    # Orígenes permitidos por CORS, separados por comas.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # PostgreSQL: el dueño solo migra; la app usa el rol sin BYPASSRLS.
    postgres_user: str = "chullpi"
    postgres_password: str = "chullpi"
    postgres_db: str = "chullpi"
    database_url_owner: str = (
        "postgresql+asyncpg://chullpi:chullpi@localhost:5432/chullpi"
    )
    database_url_app: str = (
        "postgresql+asyncpg://chullpi_app:chullpi_app_pw@localhost:5432/chullpi"
    )
    database_url_rag: str = (
        "postgresql+asyncpg://chullpi_rag:chullpi_rag_pw@localhost:5432/chullpi"
    )

    redis_url: str = "redis://localhost:6379/0"

    storage_backend: str = "local"
    storage_local_dir: str = "data/uploads"

    # Fase C — archivos privados del asistente. El backend `modal_volume` es el
    # de la demo; `local` para desarrollo y `fake` para las pruebas. Detrás de
    # AlmacenamientoArchivos, así que cambiarlo no toca la API.
    archivos_storage_backend: str = "modal_volume"
    archivos_modal_volume: str = "tax-con-fe-archivos"
    archivos_local_dir: str = "data/archivos_privados"
    archivos_max_bytes: int = 100 * 1024 * 1024  # 100 MB; camino a 1 GB después del piloto
    archivos_retencion_dias: int = 30
    archivos_limite_por_usuario_hora: int = 20
    archivos_scan_backend: str = "modal"       # modal | fake
    archivos_scan_function: str = "escanear_archivo"
    archivos_zip_max_descomprimido: int = 200 * 1024 * 1024
    archivos_zip_max_entradas: int = 5000

    # Tasa de IGV para invariantes de importacion; no es norma legal embebida.
    igv_rate: Decimal = Decimal("0.18")

    s3_endpoint: str = "http://localhost:9000"
    s3_access_key: str = "chullpi"
    s3_secret_key: str = "chullpi123"
    s3_bucket: str = "chullpi-archivos"

    jwt_secret: str = "cambiar-esto-por-un-secreto-largo"
    jwt_expire_minutes: int = 60

    # El acceso normal es Auth0. El login local queda deshabilitado salvo que
    # se active explícitamente para pruebas o demos aisladas.
    local_login_enabled: bool = False

    # Auth0 opcional: autentica identidad; autorización sigue en usuario/membresia.
    auth0_domain: str = ""
    auth0_client_id: str = ""

    # Web oficial en paralelo al corpus; no escribe en BD ni marca verificación.
    web_retrieval_enabled: bool = True
    web_search_provider: str = "auto"   # auto | brave | bing | gobpe | off
    web_search_api_key: str = ""
    web_max_pages: int = 3
    # Ruta al YAML de dominios permitidos (útil dentro de contenedores).
    sitios_permitidos_path: str = ""

    llm_provider: str = "ollama"
    llm_model: str = ""
    # Proveedores OpenAI-compatibles (Gemini, Groq, Modal Endpoints, etc.).
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_timeout_seconds: float = 120.0
    llm_max_tokens: int = 1024
    llm_json_mode: bool = True
    # Ollama/qwen3: thinking desactivado por defecto para no romper JSON estructurado.
    llm_think: bool = False
    llm_num_ctx: int = 8192
    embed_provider: str = "ollama"
    embed_model: str = ""
    ollama_url: str = "http://localhost:11434"
    ollama_timeout_seconds: float = 120.0
    ollama_keep_alive: str = "2m"
    # Proveedor Modal (LLM_PROVIDER=modal / EMBED_PROVIDER=modal).
    modal_app_name: str = "tax-con-fe"
    modal_llm_class: str = "Llm"
    rag_min_similarity: float = 0.55
    rag_incluir_prueba: bool = True

    # Normalización acotada de consultas (sin IA). Solo se compara contra el
    # vocabulario tributario cerrado y con un umbral alto.
    normalizacion_umbral_similitud: float = 0.86

    # Evaluación de respuestas (T7.B, v0). Permite cambiar la semántica sin
    # rehacer el flujo; la definición definitiva del gerente sigue pendiente.
    evaluacion_habilitada: bool = True
    evaluacion_semantica_version: str = "v0"

    # Solo para verificación manual de la UI con LLM_PROVIDER=fake.
    fake_llm_guion_file: str = ""
    fake_llm_delay_seconds: float = 0.0


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
