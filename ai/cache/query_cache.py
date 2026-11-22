import copy
import hashlib
import json
import math
import time
from collections import OrderedDict
from numbers import Real
from typing import Dict, Any, Optional

class QueryCache:
    def __init__(self, max_cache_size: int = 1000):
        if (
            isinstance(max_cache_size, bool)
            or not isinstance(max_cache_size, int)
            or max_cache_size <= 0
        ):
            raise ValueError("max_cache_size must be a positive integer.")
        self.max_cache_size = max_cache_size
        self.cache = OrderedDict()  # hash -> {data, expires_at}

    @staticmethod
    def _canonical_filters(filters: Optional[Dict[str, Any]]) -> str:
        if filters is None:
            filters = {}
        if not isinstance(filters, dict):
            raise ValueError("filters must be a dictionary or None.")

        active_containers = set()

        def validate_json_value(value: Any) -> None:
            if value is None or isinstance(value, (str, bool, int)):
                return
            if isinstance(value, float):
                if not math.isfinite(value):
                    raise ValueError("filter values must be finite JSON values.")
                return
            if isinstance(value, list):
                identity = id(value)
                if identity in active_containers:
                    raise ValueError("filters cannot contain circular references.")
                active_containers.add(identity)
                try:
                    for item in value:
                        validate_json_value(item)
                finally:
                    active_containers.remove(identity)
                return
            if isinstance(value, dict):
                identity = id(value)
                if identity in active_containers:
                    raise ValueError("filters cannot contain circular references.")
                active_containers.add(identity)
                try:
                    for key, item in value.items():
                        if not isinstance(key, str):
                            raise ValueError("filter object keys must be strings.")
                        validate_json_value(item)
                finally:
                    active_containers.remove(identity)
                return
            raise ValueError("filters must contain only JSON-serializable values.")

        try:
            validate_json_value(filters)
        except RecursionError as exc:
            raise ValueError("filters are nested too deeply to cache safely.") from exc
        try:
            return json.dumps(
                filters,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("filters must be valid JSON-serializable data.") from exc

    @staticmethod
    def _validate_dimension(name: str, value: Optional[str]) -> Optional[str]:
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{name} must be a string or None.")
        return value

    def _get_hash(
        self,
        query: str,
        mode: str,
        filters: Dict[str, Any] = None,
        session_id: Optional[str] = None,
        target_lang: Optional[str] = None,
        model_choice: Optional[str] = None,
    ) -> str:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string.")
        if not isinstance(mode, str) or not mode:
            raise ValueError("mode must be a non-empty string.")
        session_id = self._validate_dimension("session_id", session_id)
        target_lang = self._validate_dimension("target_lang", target_lang)
        model_choice = self._validate_dimension("model_choice", model_choice)
        key_data = [
            query.strip().casefold(),
            mode,
            self._canonical_filters(filters),
            session_id,
            target_lang,
            model_choice,
        ]
        key_str = json.dumps(key_data, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(key_str.encode("utf-8")).hexdigest()

    def _evict_expired(self, now: float) -> None:
        expired_keys = [
            key for key, entry in self.cache.items()
            if entry["expires_at"] <= now
        ]
        for key in expired_keys:
            del self.cache[key]

    def get(
        self,
        query: str,
        mode: str,
        filters: Dict[str, Any] = None,
        session_id: Optional[str] = None,
        target_lang: Optional[str] = None,
        model_choice: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        h = self._get_hash(
            query, mode, filters, session_id, target_lang, model_choice
        )
        self._evict_expired(time.monotonic())
        entry = self.cache.get(h)
        if entry:
            self.cache.move_to_end(h)
            return copy.deepcopy(entry["data"])
        return None

    def set(
        self,
        query: str,
        mode: str,
        data: Dict[str, Any],
        ttl_seconds: int = 300,
        filters: Dict[str, Any] = None,
        session_id: Optional[str] = None,
        target_lang: Optional[str] = None,
        model_choice: Optional[str] = None,
    ):
        try:
            ttl_value = float(ttl_seconds)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("ttl_seconds must be a positive finite number.") from exc
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, Real)
            or not math.isfinite(ttl_value)
            or ttl_value <= 0
        ):
            raise ValueError("ttl_seconds must be a positive finite number.")
        h = self._get_hash(
            query, mode, filters, session_id, target_lang, model_choice
        )
        now = time.monotonic()
        self._evict_expired(now)
        if h in self.cache:
            del self.cache[h]
        while len(self.cache) >= self.max_cache_size:
            self.cache.popitem(last=False)
        self.cache[h] = {
            "data": copy.deepcopy(data),
            "expires_at": now + ttl_value
        }
