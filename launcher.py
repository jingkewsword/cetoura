# -*- coding: utf-8 -*-
"""PyInstaller 入口（打包用；开发时用 python -m app.main）。"""

import sys

from app.main import main

if __name__ == "__main__":
    sys.exit(main())
