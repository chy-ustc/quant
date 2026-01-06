@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist logs mkdir logs

:: Load .env into environment (basic KEY=VALUE parsing)
if exist .env (
  for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    if not "%%A"=="" set "%%A=%%B"
  )
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo [%date% %time%] trading start >> logs\trading.log

:: wait for miniQMT to fully start
timeout /t 30 /nobreak >nul

:: execute rebalance (place orders)
.venv\Scripts\python.exe -m quant_etf_rotation.trading.run_trading rebalance --place-orders >> logs\trading.log 2>&1

echo [%date% %time%] trading end >> logs\trading.log
