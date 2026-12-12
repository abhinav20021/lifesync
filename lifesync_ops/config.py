"""Configuration. External side effects are opt-in and never implicitly enabled."""
from dataclasses import dataclass
from pathlib import Path
import os
from dotenv import load_dotenv

load_dotenv()

def enabled(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() in {"true", "1", "yes"}

@dataclass(frozen=True)
class Config:
    db_path: str = os.getenv("DATABASE_PATH", str(Path.cwd() / "lifesync_ops.db"))
    supervisor_token: str = os.getenv("SUPERVISOR_TOKEN", "")
    gemini_key: str = os.getenv("GEMINI_API_KEY", "")
    use_google_cloud: bool = enabled("GOOGLE_GENAI_USE_VERTEXAI") or enabled("GOOGLE_GENAI_USE_ENTERPRISE")
    cloud_project: str = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    cloud_location: str = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    live_model: str = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live")
    text_model: str = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.8-flash")
    agents_use_gemini: bool = enabled("AGENTS_USE_GEMINI")
    event_webhook_secret: str = os.getenv("EVENT_WEBHOOK_SECRET", "")
    external: bool = enabled("ENABLE_EXTERNAL_ACTIONS")
    snow_url: str = os.getenv("SERVICENOW_URL", "").rstrip("/")
    snow_user: str = os.getenv("SERVICENOW_USER", "")
    snow_password: str = os.getenv("SERVICENOW_PASSWORD", "")
    chat_url: str = os.getenv("GOOGLE_CHAT_WEBHOOK_URL", "")
    twilio_sid: str = os.getenv("TWILIO_ACCOUNT_SID", "")
    twilio_auth: str = os.getenv("TWILIO_AUTH_TOKEN", "")
    twilio_from: str = os.getenv("TWILIO_FROM_NUMBER", "")
    technician_phone: str = os.getenv("TECHNICIAN_PHONE", "")
    call_allowlist: tuple[str, ...] = tuple(x.strip() for x in os.getenv("CALL_ALLOWLIST", "").split(",") if x.strip())
    public_base: str = os.getenv("PUBLIC_HTTPS_BASE_URL", "").rstrip("/")
    # Staging deployment security. Local development keeps browser login off by default.
    public_deployment: bool = enabled("PUBLIC_DEPLOYMENT")
    public_guest_demo: bool = enabled("PUBLIC_GUEST_DEMO")
    app_password: str = os.getenv("APP_ACCESS_PASSWORD", "")
    session_secret: str = os.getenv("APP_SESSION_SECRET", "")

    @property
    def staging_ready(self) -> bool:
        return (len(self.app_password) >= 16 and len(self.session_secret) >= 32
                and self.app_password != self.supervisor_token)

    @property
    def gemini_ready(self) -> bool:
        return bool(self.gemini_key or (self.use_google_cloud and self.cloud_project))

    @property
    def supervisor_ready(self) -> bool:
        return (len(self.supervisor_token) >= 16 and self.supervisor_token != "REPLACE_WITH_A_STRONG_RANDOM_SECRET")

config = Config()
