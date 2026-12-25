"""Cotacoes atuais para exibicao e conversao BRL/USD/EUR/PLN.

Fonte primaria gratuita sem chave: NBP (banco central da Polonia),
tabela A de taxas medias oficiais em PLN, que inclui BRL, USD e EUR.
Reserva: Frankfurter (taxas de referencia do BCE). Os dados guardados
continuam na moeda original; a conversao e so de exibicao.

A resposta traz a data da cotacao, a fonte/tabela e o instante da
consulta (fetched_at), para a tela mostrar em letras pequenas de onde
veio a taxa e quando foi buscada. Cache curto (15 min) para ficar o
mais atual possivel sem martelar a fonte.
"""
import logging
import time
from datetime import datetime, timezone

import requests

logger = logging.getLogger(__name__)

DISPLAY_CURRENCIES = ("BRL", "USD", "EUR", "PLN")
_FOREIGN = ("BRL", "USD", "EUR")
# Unidades de cada moeda por 1 PLN (aproximado, so para emergencia).
_FALLBACK_RATES = {"BRL": 1.37, "USD": 0.24, "EUR": 0.23, "PLN": 1.0}
_cache: dict = {"at": 0.0, "data": None}
CACHE_SECONDS = 15 * 60


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fetch_nbp() -> dict:
    """Tabela A do NBP: mid = PLN por 1 unidade da moeda estrangeira.
    Invertemos para unidades da moeda por 1 PLN (formato do app)."""
    resp = requests.get(
        "https://api.nbp.pl/api/exchangerates/tables/A/",
        params={"format": "json"}, timeout=10)
    resp.raise_for_status()
    table = resp.json()[0]
    mids = {row["code"]: float(row["mid"]) for row in table["rates"]}
    rates = {c: 1.0 / mids[c] for c in _FOREIGN}
    rates["PLN"] = 1.0
    return {"base": "PLN", "rates": rates, "date": table.get("effectiveDate"),
            "source": "NBP (banco central da Polônia)",
            "table": table.get("no"), "fetched_at": _now_iso(),
            "fallback": False}


def _fetch_frankfurter() -> dict:
    resp = requests.get(
        "https://api.frankfurter.dev/v1/latest",
        params={"base": "PLN", "symbols": ",".join(_FOREIGN)},
        timeout=10)
    resp.raise_for_status()
    payload = resp.json()
    rates = {c: float(payload["rates"][c]) for c in _FOREIGN}
    rates["PLN"] = 1.0
    return {"base": "PLN", "rates": rates, "date": payload.get("date"),
            "source": "Frankfurter (BCE)", "table": None,
            "fetched_at": _now_iso(), "fallback": False}


def get_rates() -> dict:
    now = time.time()
    if _cache["data"] and now - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    for fetch in (_fetch_nbp, _fetch_frankfurter):
        try:
            data = fetch()
            _cache.update(at=now, data=data)
            return data
        except Exception as exc:  # rede fora, fonte fora do ar etc.
            logger.warning("cotacao indisponivel em %s: %s",
                           fetch.__name__, exc)
    if _cache["data"]:
        return {**_cache["data"], "fallback": True}
    return {"base": "PLN", "rates": dict(_FALLBACK_RATES), "date": None,
            "source": "aproximada (fonte indisponivel)", "table": None,
            "fetched_at": _now_iso(), "fallback": True}
