import json
import logging
import threading
import time
from datetime import UTC, datetime

import httpx

from ratatosk.core.config import settings
from ratatosk.core.dynamic_settings import dynamic_settings

logger = logging.getLogger(__name__)

_FALLBACK_RATES: dict[str, float] = {
    "USD": 1.0,
    "EUR": 0.92,
    "GBP": 0.79,
    "CHF": 0.88,
    "CAD": 1.36,
    "AUD": 1.53,
    "JPY": 150.0,
    "CNY": 7.25,
}


def _fallback_dictionary() -> dict:
    return {
        "base_code": "USD",
        "time_next_update_unix": int(time.time()) + 3600,
        "rates": dict(_FALLBACK_RATES),
    }


class CurrencyManager:
    def __init__(self) -> None:
        self._refresh_lock = threading.Lock()
        self._refreshing = False
        self.dictionary = self.load_converter_reference()
        self.next_update = datetime.fromtimestamp(
            self.dictionary["time_next_update_unix"], tz=UTC
        )

    def _refresh(self) -> None:
        try:
            data = self.load_converter_reference(force_update=True)
            self.dictionary = data
            self.next_update = datetime.fromtimestamp(
                data["time_next_update_unix"], tz=UTC
            )
        except Exception:  # noqa: BLE001
            # Back off 15 minutes before retrying a failed network refresh
            self.next_update = datetime.fromtimestamp(time.time() + 900, tz=UTC)
        finally:
            with self._refresh_lock:
                self._refreshing = False

    def _trigger_async_refresh(self) -> None:
        with self._refresh_lock:
            if self._refreshing:
                return
            self._refreshing = True
        threading.Thread(
            target=self._refresh, name="ratatosk-currency-refresh", daemon=True
        ).start()

    def convert(self, price_usd: float, currency: str) -> float:
        if datetime.now(UTC) >= self.next_update:
            self._trigger_async_refresh()
        rates = self.dictionary.get("rates") or _FALLBACK_RATES
        code = (currency or "USD").upper()
        rate = rates.get(code)
        if rate is None:
            raise KeyError(code)
        return price_usd * float(rate)

    def auto_convert(self, price_usd: float) -> float:
        return self.convert(price_usd, dynamic_settings.currency)

    def load_converter_reference(self, force_update: bool = False) -> dict:
        cache_file = settings.app_dir / "ExchangeRate.json"

        if cache_file.exists() and not force_update:
            try:
                cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
                next_update = datetime.fromtimestamp(
                    cached_data["time_next_update_unix"], tz=UTC
                )
                if datetime.now(UTC) < next_update:
                    return cached_data
            except (ValueError, KeyError, OSError):
                pass

        try:
            response = httpx.get("https://open.er-api.com/v6/latest/USD", timeout=4.0)
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and isinstance(data.get("rates"), dict):
                try:
                    cache_file.write_text(
                        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                except OSError:
                    pass
                return data
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.debug("Exchange rate fetch unavailable, using fallback: %s", exc)

        if cache_file.exists():
            try:
                return json.loads(cache_file.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass

        return _fallback_dictionary()


currency_manager = CurrencyManager()
