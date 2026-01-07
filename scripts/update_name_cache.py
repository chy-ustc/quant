#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""更新合约名称缓存 - 拉取全量 ETF + 股票"""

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

from src.quant_etf_rotation.miniqmt.xtquant_env import import_xtdata
from src.quant_etf_rotation.core.instrument_names import update_instrument_name

xtdata = import_xtdata()

# 要拉取的板块列表
sectors = [
    "沪深ETF",
    "沪深A股",
]

total = 0
success = 0

for sector in sectors:
    stock_list = xtdata.get_stock_list_in_sector(sector) or []
    print(f"[{sector}] Found {len(stock_list)} instruments")
    total += len(stock_list)

    for code in stock_list:
        try:
            detail = xtdata.get_instrument_detail(code)
            if detail:
                name = detail.get("InstrumentName", "")
                if name:
                    update_instrument_name(code, name)
                    success += 1
        except Exception as e:
            print(f"Error {code}: {e}")

print(f"\nTotal: Updated {success}/{total} names")

# 检查缓存文件
cache_file = root / ".instrument_names.json"
if cache_file.exists():
    import json
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    print(f"Cache file: {len(data)} entries")
else:
    print("Cache file not found!")
