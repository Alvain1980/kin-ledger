"""Точка входа: python run.py → http://127.0.0.1:8770"""

import uvicorn

from familytree.config import HOST, PORT

if __name__ == "__main__":
    uvicorn.run("familytree.app:app", host=HOST, port=PORT)
