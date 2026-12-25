"""Точка входа: python run.py → http://127.0.0.1:8770"""

import sys

# Страховка от UnicodeEncodeError на не-кирилличных консолях (cp1252: CI GitHub
# Windows и т.п.). Служебные print ниже английские (ASCII), но errors="replace"
# страхует динамический не-ASCII (имена/данные в логах и traceback): не-кодируемые
# символы заменяются на '?' вместо падения процесса.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:
        pass  # stdout=None (pythonw без консоли) или поток не TextIOWrapper

import uvicorn

from familytree.config import HOST, PORT, lan_addresses, network_mode

if __name__ == "__main__":
    print(f"[Kin Ledger] Local: http://127.0.0.1:{PORT}", flush=True)
    if network_mode:
        addrs = lan_addresses()
        if addrs:
            for ip in addrs:
                print(
                    f"[Kin Ledger] Network: http://{ip}:{PORT} (bearer key required)",
                    flush=True,
                )
        else:
            print(
                "[Kin Ledger] Network: address not determined (no external interface).",
                flush=True,
            )
    else:
        print(
            "[Kin Ledger] Network: server is localhost-only; "
            "for LAN set KINLEDGER_HOST=0.0.0.0.",
            flush=True,
        )
    uvicorn.run("familytree.app:app", host=HOST, port=PORT)
