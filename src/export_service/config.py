"""Service settings, read from environment variables or a `.env` file."""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# The folder that holds the package's parent folder: the project root in a
# source checkout (src/export_service) and the bundle root in an offline
# package (app/export_service).
APP_HOME = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # .env lives in the app folder, whatever folder the service is started from.
    model_config = SettingsConfigDict(env_file=APP_HOME / ".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000

    var_dir: Path = Field(default=APP_HOME / "var")

    # Signs session cookies. Keep it secret and stable: changing it logs everyone out.
    app_secret_key: SecretStr
    session_ttl_minutes: int = 480
    session_cookie_secure: bool = True

    local_admin_username: str = "admin"
    # Used only the first time the service starts, to create the Local Admin.
    local_admin_initial_password: SecretStr | None = None

    log_level: str = "INFO"
    log_file_max_bytes: int = 10 * 1024 * 1024
    log_file_backups: int = 5
