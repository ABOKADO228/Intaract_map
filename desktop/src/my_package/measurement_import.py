"""Measurement file selection only. Content is interpreted exclusively by the AI assistant."""
from pathlib import Path

SUPPORTED_MEASUREMENT_SUFFIXES = {".gis", ".las", ".car"}

def is_supported_measurement_file(file_path: str | Path) -> bool:
    return Path(file_path).suffix.lower() in SUPPORTED_MEASUREMENT_SUFFIXES
