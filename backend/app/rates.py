"""Cotacoes atuais para exibicao em BRL/USD/EUR.

Fonte gratuita sem chave: Frankfurter (taxas de referencia do BCE).
Os dados continuam guardados na moeda original (padrao PLN); a conversao
e so de exibicao. Se a fonte falhar, usa a ultima cotacao conhecida em
memoria ou, em ultimo caso, valores aproximados marcados como fallback.
"""
import logging
import time

import requests

logger = logging.getLogger(__name__)

DISPLAY_CURRENCIES = ("BRL", "USD", "EUR")
# Unidades de cada moeda por 1 PLN (aproximado, so para emergencia).
_FALLBACK_RATES = {"BRL": 1.37, "USD": 0.24, "EUR": 0.23}
_cache: dict = {"at": 0.0, "data": None}
CACHE_SECONDS = 6 * 3600


def _fetch() -> dict:
    resp = requests.get(
        "https://api.frankfurter.dev/v1/latest",
        params={"base": "PLN", "symbols": ",".join(DISPLAY_CURRENCIES)},
        timeout=10,
    )
    resp.raise_for_status()
    payload = resp.json()
    rates = {c: float(payload["rates"][c]) for c in DISPLAY_CURRENCIES}
    return {"base": "PLN", "rates": rates, "date": payload.get("date"),
            "source": "Frankfurter (BCE)", "fallback": False}


def get_rates() -> dict:
    now = time.time()
    if _cache["data"] and now - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    try:
        data = _fetch()
        _cache.update(at=now, data=data)
        return data
    except Exception as exc:  # rede fora, fonte fora do ar etc.
        logger.warning("cotacao indisponivel, usando fallback: %s", exc)
        if _cache["data"]:
            return {**_cache["data"], "fallback": True}
        return {"base": "PLN", "rates": dict(_FALLBACK_RATES), "date": None,
                "source": "aproximada (fonte indisponivel)", "fallback": True}
