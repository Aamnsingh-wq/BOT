from __future__ import annotations

from typing import Any


class WalletService:
    @staticmethod
    def ensure_wallet(user_id: Any) -> dict:
        return {"user_id": str(user_id), "balance": 0, "transactions": []}

    @staticmethod
    def credit(wallet: dict, amount: float) -> dict:
        wallet["balance"] = float(wallet.get("balance", 0)) + float(amount)
        wallet.setdefault("transactions", []).append({"type": "credit", "amount": float(amount)})
        return wallet

    @staticmethod
    def debit(wallet: dict, amount: float) -> dict:
        wallet["balance"] = float(wallet.get("balance", 0)) - float(amount)
        wallet.setdefault("transactions", []).append({"type": "debit", "amount": float(amount)})
        return wallet


wallet_service = WalletService()
