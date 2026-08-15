from __future__ import annotations

import asyncio
import datetime
from typing import Any

import aiohttp


async def ltc_usd_price() -> float:
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0", "Accept": "application/json"}
    try:
        url = "https://api.coingecko.com/api/v3/simple/price?ids=litecoin&vs_currencies=usd"
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status == 200:
                    data = await response.json()
                    value = (data or {}).get("litecoin", {}).get("usd")
                    if value:
                        return float(value)
    except Exception:
        pass

    try:
        url2 = "https://api.coincap.io/v2/assets/litecoin"
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url2, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status == 200:
                    data = await response.json()
                    value = (data or {}).get("data", {}).get("priceUsd")
                    if value:
                        return float(value)
    except Exception:
        pass

    return 0.0


def accounts(pay: dict, key: str) -> list:
    accs = pay.get(f"{key}_accounts")
    if accs:
        return accs
    single = pay.get(key)
    return [{"name": "main", "value": single}] if single else []


def find_account(pay: dict, key: str, name: str | None = None) -> dict | None:
    accs = accounts(pay, key)
    if not accs:
        return None
    if not name:
        return accs[0]
    for item in accs:
        if str(item.get("name", "")).lower() == name.lower():
            return item
    return None


def set_account(pay: dict, key: str, name: str, value: str) -> None:
    accs = accounts(pay, key)
    match = False
    for item in accs:
        if str(item.get("name", "")).lower() == name.lower():
            item["value"] = value
            match = True
            break
    if not match:
        accs.append({"name": name, "value": value})
    pay[f"{key}_accounts"] = accs
    pay[key] = accs[0]["value"] if accs else None


def remove_account(pay: dict, key: str, name: str) -> bool:
    accs = accounts(pay, key)
    filtered = [item for item in accs if str(item.get("name", "")).lower() != name.lower()]
    if len(filtered) == len(accs):
        return False
    pay[f"{key}_accounts"] = filtered
    pay[key] = filtered[0]["value"] if filtered else None
    return True


class PaymentService:
    @staticmethod
    async def calculate_ltc_total(amount: float, usd_rate: float | None = None) -> float:
        rate = usd_rate if usd_rate is not None else await ltc_usd_price()
        if not rate:
            return 0.0
        return float(amount) / float(rate)


payment_service = PaymentService()
