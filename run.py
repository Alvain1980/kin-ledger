"""Точка входа: python run.py → http://127.0.0.1:8770"""

import uvicorn

from familytree.config import HOST, PORT, lan_addresses, network_mode

if __name__ == "__main__":
    print(f"[Kin Ledger] Локально: http://127.0.0.1:{PORT}", flush=True)
    if network_mode:
        addrs = lan_addresses()
        if addrs:
            for ip in addrs:
                print(
                    f"[Kin Ledger] Из сети: http://{ip}:{PORT} (нужен bearer-ключ)",
                    flush=True,
                )
        else:
            print(
                "[Kin Ledger] Из сети: адрес не определён (нет внешнего интерфейса).",
                flush=True,
            )
    else:
        print(
            "[Kin Ledger] Сеть: сервер только на localhost; "
            "для LAN задай FAMILYTREE_HOST=0.0.0.0.",
            flush=True,
        )
    uvicorn.run("familytree.app:app", host=HOST, port=PORT)
