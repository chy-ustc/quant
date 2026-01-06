@echo off
chcp 65001 >nul
cd /d "%~dp0"

:: Load .env into environment (basic KEY=VALUE parsing)
if exist .env (
  for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    if not "%%A"=="" set "%%A=%%B"
  )
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo waiting until trade time, then rebalance (place orders)...
.venv\Scripts\python.exe -m quant_etf_rotation.trading.run_trading rebalance --wait --place-orders %*
pause
