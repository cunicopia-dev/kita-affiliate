"""Configuration for kita-affiliate. Everything comes from the environment.

Shapes only — never commit values. See .env.example.
"""
import os
from dataclasses import dataclass, field
from typing import Callable, Optional, Dict, Any


@dataclass
class AffiliateConfig:
    database_url: str = field(default_factory=lambda: os.environ.get("DATABASE_URL", ""))
    db_schema: str = field(default_factory=lambda: os.environ.get("KITA_DB_SCHEMA", "app"))
    admin_api_key: str = field(
        default_factory=lambda: os.environ.get("KITA_AFFILIATE_ADMIN_KEY", "")
    )
    default_commission_rate: float = field(
        default_factory=lambda: float(os.environ.get("KITA_DEFAULT_COMMISSION_RATE", "20.0"))
    )
    code_query_param: str = field(
        default_factory=lambda: os.environ.get("KITA_AFFILIATE_CODE_PARAM", "aff")
    )
    terms_affiliate_version: str = field(
        default_factory=lambda: os.environ.get("KITA_TERMS_AFFILIATE_VERSION", "1.0")
    )
    terms_tos_version: str = field(
        default_factory=lambda: os.environ.get("KITA_TERMS_TOS_VERSION", "1.0")
    )
    terms_privacy_version: str = field(
        default_factory=lambda: os.environ.get("KITA_TERMS_PRIVACY_VERSION", "1.0")
    )

    # Bring-your-own hooks. The service never sends email or touches object
    # storage directly. Notification failures never fail the operation.
    on_application_received: Optional[Callable[[Dict[str, Any]], None]] = None
    on_affiliate_approved: Optional[Callable[[Dict[str, Any]], None]] = None

    def validate(self) -> None:
        if not self.database_url:
            raise ValueError("DATABASE_URL must be set")
        if not self.admin_api_key:
            raise ValueError("KITA_AFFILIATE_ADMIN_KEY must be set")
