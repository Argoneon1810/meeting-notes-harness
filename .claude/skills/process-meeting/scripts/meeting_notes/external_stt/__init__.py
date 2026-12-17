"""범용 외부 STT 텍스트 가져오기 경계."""
from __future__ import annotations

from meeting_notes.external_stt.contract import ExternalDocument, ExternalImporter, ExternalSttError, parse_importer_json
from meeting_notes.external_stt.default_parser import DefaultTextImporter
from meeting_notes.external_stt.registry import (
    DEFAULT_CONFIG,
    ENV_CONFIG,
    ImporterSpec,
    RegistryStatus,
    inspect_registry,
    read_external_text,
)

__all__ = [
    "DEFAULT_CONFIG",
    "DefaultTextImporter",
    "ENV_CONFIG",
    "ExternalDocument",
    "ExternalImporter",
    "ExternalSttError",
    "ImporterSpec",
    "RegistryStatus",
    "inspect_registry",
    "parse_importer_json",
    "read_external_text",
]
