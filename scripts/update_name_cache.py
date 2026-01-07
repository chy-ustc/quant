#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""更新合约名称缓存"""

import sys
from pathlib import Path

# 加载 .env
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

try:
    from dotenv import load_dotenv
    load_dotenv(root / ".env")
except ImportError:
    pass

from src.quant_etf_rotation.miniqmt.data_fetcher import DataFetcher

pool = ["513100.SH", "518880.SH", "159915.SZ", "511220.SH", "511880.SH"]

fetcher = DataFetcher()
for code in pool:
    print(f"Downloading {code}...")
    try:
        fetcher.download_history(code, "1d", "")
        name = fetcher.get_instrument_name(code)
        print(f"  -> {name}")
    except Exception as e:
        print(f"  -> Error: {e}")

# 检查缓存文件
cache_file = root / ".instrument_names.json"
if cache_file.exists():
    print(f"\nCache file created: {cache_file}")
    print(cache_file.read_text(encoding="utf-8"))
else:
    print("\nCache file not found!")
