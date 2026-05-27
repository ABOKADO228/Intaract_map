"""Импорт прикладных файлов замеров с попыткой определить точку на карте."""

import json
import re

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional


SUPPORTED_MEASUREMENT_SUFFIXES = {".gis", ".las", ".car"}

LOCALITY_HINTS = {
    "васкелово": (60.3938, 30.3546),
    "юкки": (60.1106, 30.2857),
    "копорье": (59.7106, 29.0399),
}

SKIP_PLACE_TOKENS = {
    "doc",
    "document",
    "документ",
    "скв",
    "скважина",
    "п",
    "пр",
    "л",
    "с",
}

PERSON_TOKENS = {
    "сергей",
    "коля",
}


@dataclass
class MeasurementFileInfo:
    file_path: Path
    file_format: str
    encoding: str
    district: str
    point_name: str
    identifier: str
    lat: Optional[float] = None
    lng: Optional[float] = None
    coordinate_source: str = ""
    geocode_queries: list[str] = field(default_factory=list)


@dataclass
class GeocodeResult:
    lat: float
    lng: float
    display_name: str = ""
    source: str = "geocoder"


def is_supported_measurement_file(file_path: str | Path) -> bool:
    return Path(file_path).suffix.lower() in SUPPORTED_MEASUREMENT_SUFFIXES


def parse_measurement_file(file_path: str | Path) -> MeasurementFileInfo:
    path = Path(file_path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_MEASUREMENT_SUFFIXES:
        raise ValueError(f"Формат {suffix or '<без расширения>'} не поддерживается.")

    data = path.read_bytes()
    text, encoding = _decode_measurement_text(data, suffix)
    lat, lng = _extract_coordinates(text)
    district, identifier = _extract_title_parts(path, text, suffix)
    point_name = _build_point_name(district, identifier or path.stem)
    queries = _build_geocode_queries(district)

    coordinate_source = "координаты из файла" if lat is not None and lng is not None else ""

    return MeasurementFileInfo(
        file_path=path,
        file_format=suffix.lstrip(".").upper(),
        encoding=encoding,
        district=district,
        point_name=point_name,
        identifier=identifier or path.stem,
        lat=lat,
        lng=lng,
        coordinate_source=coordinate_source,
        geocode_queries=queries,
    )


def resolve_measurement_coordinates(
    info: MeasurementFileInfo,
    geocoder: Optional[Callable[[str], Optional[GeocodeResult]]] = None,
    fallback_coordinates: Optional[tuple[float, float]] = None,
) -> MeasurementFileInfo:
    if info.lat is not None and info.lng is not None:
        return info

    for query in info.geocode_queries:
        result = geocoder(query) if geocoder else geocode_location(query)
        if result:
            info.lat = result.lat
            info.lng = result.lng
            info.coordinate_source = result.source
            return info

    hint = _locality_hint(info.district)
    if hint:
        info.lat, info.lng = hint
        info.coordinate_source = "локальный справочник"
        return info

    if fallback_coordinates:
        info.lat, info.lng = fallback_coordinates
        info.coordinate_source = "центр текущей карты"

    return info


def geocode_location(
    query: str,
    cache_path: Optional[str | Path] = None,
    timeout: float = 8.0,
) -> Optional[GeocodeResult]:
    normalized_query = " ".join(str(query or "").split())
    if not normalized_query:
        return None

    cache = _load_geocode_cache(cache_path)
    cache_key = normalized_query.casefold()
    if cache_key in cache:
        cached = cache[cache_key]
        return GeocodeResult(
            lat=float(cached["lat"]),
            lng=float(cached["lng"]),
            display_name=cached.get("display_name", ""),
            source="кэш геокодирования",
        )

    try:
        import requests

        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": normalized_query,
                "format": "jsonv2",
                "limit": 1,
                "addressdetails": 1,
                "accept-language": "ru",
            },
            headers={"User-Agent": "Intaract-map/1.0 measurement import"},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception:
        return _hint_result(normalized_query)

    if not payload:
        return _hint_result(normalized_query)

    item = payload[0]
    result = GeocodeResult(
        lat=float(item["lat"]),
        lng=float(item["lon"]),
        display_name=item.get("display_name", ""),
        source="OpenStreetMap Nominatim",
    )
    if cache_path:
        cache[cache_key] = {
            "lat": result.lat,
            "lng": result.lng,
            "display_name": result.display_name,
        }
        _save_geocode_cache(cache_path, cache)

    return result


def _decode_measurement_text(data: bytes, suffix: str) -> tuple[str, str]:
    preferred = {
        ".car": ["cp1251", "utf-8-sig", "cp866", "mac_cyrillic"],
        ".las": ["cp866", "mac_cyrillic", "cp1251", "utf-8-sig"],
        ".gis": ["cp1251", "cp866", "utf-8-sig", "mac_cyrillic"],
    }.get(suffix, ["utf-8-sig", "cp1251", "cp866", "mac_cyrillic"])

    best_text = ""
    best_encoding = preferred[0]
    best_score = -1
    for encoding in preferred:
        text = data.decode(encoding, errors="ignore")
        score = _decode_score(text)
        if score > best_score:
            best_text = text
            best_encoding = encoding
            best_score = score

    return best_text.replace("\x00", "\n"), best_encoding


def _decode_score(text: str) -> int:
    cyrillic_count = sum(1 for char in text[:8000] if "А" <= char <= "я" or char in "ёЁ")
    keyword_score = sum(
        text.casefold().count(keyword)
        for keyword in ("участок", "скв", "глубина", "well", "loc", "координ")
    )
    replacement_penalty = text.count("�")
    return cyrillic_count + keyword_score * 30 - replacement_penalty * 5


def _extract_coordinates(text: str) -> tuple[Optional[float], Optional[float]]:
    lat = _extract_labeled_number(
        text,
        [
            r"lat(?:itude)?",
            r"широта",
            r"с\.?\s*ш\.?",
        ],
    )
    lng = _extract_labeled_number(
        text,
        [
            r"lon(?:gitude)?",
            r"long",
            r"долгота",
            r"в\.?\s*д\.?",
        ],
    )
    if _valid_lat_lng(lat, lng):
        return lat, lng

    coord_pattern = re.compile(
        r"(?:коорд(?:инаты)?|coord(?:inates)?)"
        r".{0,80}?(-?\d{1,3}(?:[.,]\d+)?)"
        r"[^\d-]{1,30}(-?\d{1,3}(?:[.,]\d+)?)",
        re.IGNORECASE | re.DOTALL,
    )
    for match in coord_pattern.finditer(text):
        first = _to_float(match.group(1))
        second = _to_float(match.group(2))
        if _valid_lat_lng(first, second):
            return first, second
        if _valid_lat_lng(second, first):
            return second, first

    return None, None


def _extract_labeled_number(text: str, labels: list[str]) -> Optional[float]:
    for label in labels:
        pattern = re.compile(
            rf"{label}[^\d-]{{0,40}}(-?\d{{1,3}}(?:[.,]\d+)?)",
            re.IGNORECASE,
        )
        match = pattern.search(text)
        if match:
            return _to_float(match.group(1))

    return None


def _to_float(value: str | None) -> Optional[float]:
    if value is None:
        return None

    try:
        return float(value.replace(",", "."))
    except ValueError:
        return None


def _valid_lat_lng(lat: Optional[float], lng: Optional[float]) -> bool:
    return (
        lat is not None
        and lng is not None
        and -90 <= lat <= 90
        and -180 <= lng <= 180
    )


def _extract_title_parts(path: Path, text: str, suffix: str) -> tuple[str, str]:
    if suffix == ".car":
        work_area = _first_line_value(text, r"Участок\s+работ\s+(.+)")
        well_number = _first_line_value(text, r"№\s*скв\s+(.+)")
        identifier = well_number or work_area or path.stem
        district = _place_from_identifier(work_area or identifier or path.stem)
        return district, identifier

    if suffix == ".las":
        las_identifier = _las_field_value(text, "WELL") or path.stem
        location = _las_field_value(text, "LOC") or _las_field_value(text, "FLD")
        district = _place_from_identifier(location or path.stem)
        return district, las_identifier

    district = _place_from_identifier(path.stem)
    return district, path.stem


def _first_line_value(text: str, pattern: str) -> str:
    match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
    return _clean_text(match.group(1)) if match else ""


def _las_field_value(text: str, mnemonic: str) -> str:
    pattern = re.compile(rf"^{re.escape(mnemonic)}\.[^:]*:(.*)$", re.IGNORECASE | re.MULTILINE)
    match = pattern.search(text)
    if not match:
        return ""

    value = _clean_text(match.group(1))
    if value.casefold() in {
        "скважина",
        "площадь",
        "положение",
        "область",
        "компания",
    }:
        return ""

    return value


def _place_from_identifier(identifier: str) -> str:
    text = _clean_text(identifier)
    if not text:
        return ""

    tokens = re.findall(r"[A-Za-zА-Яа-яЁё]+", text)
    place_tokens = []
    for token in tokens:
        normalized = token.casefold()
        if normalized in SKIP_PLACE_TOKENS or normalized in PERSON_TOKENS:
            continue
        if len(normalized) <= 1:
            continue
        if token.isascii() and not place_tokens:
            continue

        place_tokens.append(_title_token(token))
        if len(place_tokens) >= 2:
            break

    return " ".join(place_tokens)


def _title_token(token: str) -> str:
    if not token:
        return token

    return token[:1].upper() + token[1:].lower()


def _build_point_name(district: str, identifier: str) -> str:
    clean_identifier = _clean_text(identifier)
    if district and clean_identifier:
        return f"{district} - {clean_identifier}"

    return clean_identifier or "Импортированная точка"


def _build_geocode_queries(district: str) -> list[str]:
    clean_district = _clean_text(district)
    if not clean_district:
        return []

    queries = [
        f"{clean_district}, Ленинградская область, Россия",
        f"{clean_district}, Россия",
    ]

    first_word = clean_district.split()[0]
    if first_word != clean_district:
        queries.append(f"{first_word}, Ленинградская область, Россия")

    return queries


def _locality_hint(district: str) -> Optional[tuple[float, float]]:
    normalized = str(district or "").casefold()
    for key, coords in LOCALITY_HINTS.items():
        if key in normalized:
            return coords

    return None


def _hint_result(query: str) -> Optional[GeocodeResult]:
    coords = _locality_hint(query)
    if not coords:
        return None

    return GeocodeResult(coords[0], coords[1], display_name=query, source="локальный справочник")


def _clean_text(value: str | None) -> str:
    return " ".join(str(value or "").replace("\x00", " ").split())


def _load_geocode_cache(cache_path: Optional[str | Path]) -> dict:
    if not cache_path:
        return {}

    path = Path(cache_path)
    if not path.exists():
        return {}

    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
            return payload if isinstance(payload, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_geocode_cache(cache_path: str | Path, cache: dict) -> None:
    path = Path(cache_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(cache, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except OSError:
        return
