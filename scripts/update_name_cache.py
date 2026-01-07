#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""更新合约名称缓存 - 拉取全量 ETF"""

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

# 获取沪深 ETF 列表
etf_list = xtdata.get_stock_list_in_sector("沪深ETF") or []
print(f"Found {len(etf_list)} ETFs")

# 批量获取名称并更新缓存
success = 0
for code in etf_list:
    try:
        detail = xtdata.get_instrument_detail(code)
        if detail:
            name = detail.get("InstrumentName", "")
            if name:
                update_instrument_name(code, name)
                success += 1
    except Exception as e:
        print(f"Error {code}: {e}")

print(f"Updated {success}/{len(etf_list)} ETF names")

# 检查缓存文件
cache_file = root / ".instrument_names.json"
if cache_file.exists():
    import json
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    print(f"\nCache file: {len(data)} entries")
else:
    print("\nCache file not found!")
