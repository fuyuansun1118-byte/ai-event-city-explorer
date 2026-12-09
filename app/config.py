"""Local credentials; only readiness booleans may leave this module."""
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env', override=False)


def configured(name: str) -> bool:
    value = os.getenv(name, '').strip()
    return bool(value) and not value.lower().startswith(('your_', 'replace_', 'paste_'))


def credential_status() -> dict:
    return {
        'predicthq_configured': configured('PREDICTHQ_API_TOKEN'),
        'event_provider': os.getenv('EVENT_PROVIDER', 'predicthq'),
        'ticketmaster_configured': configured('TICKETMASTER_API_KEY'),
        'openai_configured': configured('OPENAI_API_KEY'),
        'openai_model_configured': configured('OPENAI_MODEL'),
        'llm_mode': 'fixture' if os.getenv('LLM_MODE', '').strip().lower() == 'fixture' else 'openai',
    }
