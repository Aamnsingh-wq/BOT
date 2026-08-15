from core.database import load_data, save_data, load_stock, save_stock


def get_wallet_state(user_id: str) -> dict:
    data = load_data()
    wallets = data.setdefault("wallets", {})
    wallet = wallets.setdefault(str(user_id), {"balance": 0, "transactions": []})
    return wallet


def save_wallet_state(user_id: str, wallet: dict) -> None:
    data = load_data()
    data.setdefault("wallets", {})[str(user_id)] = wallet
    save_data(data)
