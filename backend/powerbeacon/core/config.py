import tomllib
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic import field_validator
from pydantic_settings import BaseSettings


def _read_app_version() -> str:
    pyproject_path = Path(__file__).resolve().parents[2] / "pyproject.toml"
    with pyproject_path.open("rb") as pyproject_file:
        pyproject = tomllib.load(pyproject_file)

    return pyproject["project"]["version"]


def parse_encryption_keys(value: str) -> list[str]:
    """Split and check a CREDENTIALS_ENCRYPTION_KEY value.

    Raises ValueError naming the position of a key that is not a valid Fernet key.
    """
    keys = [key.strip() for key in value.split(",") if key.strip()]
    for position, key in enumerate(keys, start=1):
        try:
            Fernet(key.encode())
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"CREDENTIALS_ENCRYPTION_KEY: key {position} is not a valid Fernet key "
                "(32 url-safe base64-encoded bytes). Generate one with "
                '`python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"`.'
            ) from exc
    return keys


class Settings(BaseSettings):
    # Version
    app_version: str = _read_app_version()

    # Database
    db_url: str = "postgresql+psycopg2://powerbeacon:changeMe@db:5432/powerbeacon"

    # Authentication
    jwt_secret: str = "your-secret-key-change-in-production"
    jwt_expiration_hours: int = 24

    # Key that encrypts device power credentials (BMC passwords...) at rest.
    # A Fernet key (urlsafe base64 of 32 bytes), or several separated by commas
    # to rotate keys: the first encrypts, all of them decrypt. When empty, a key
    # is derived from jwt_secret, so changing jwt_secret then makes stored
    # credentials unreadable until they are entered again.
    credentials_encryption_key: str = ""

    # CORS
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:80",
        "http://localhost:8000",
    ]

    # Security
    password_min_length: int = 8

    @field_validator("credentials_encryption_key")
    @classmethod
    def _check_credentials_encryption_key(cls, value: str) -> str:
        # Fail at startup rather than on the first saved BMC password.
        return ",".join(parse_encryption_keys(value))

    class Config:
        env_file = ".env"
        case_sensitive = False


settings = Settings()
