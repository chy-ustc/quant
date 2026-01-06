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

set "STOPLOSS_PLACE=%STOPLOSS_PLACE_ORDERS%"
if "%STOPLOSS_PLACE%"=="" set "STOPLOSS_PLACE=0"

set "PLACE_ARGS="
if "%STOPLOSS_PLACE%"=="1" set "PLACE_ARGS=--place-orders"

set "NOTIFY_ARGS="
if /i "%TRADING_NOTIFY_WEBHOOK_FORMAT%"=="pushplus" (
  if not "%PUSHPLUS_TOKEN%"=="" (
    set "NOTIFY_ARGS=--notify-format pushplus --pushplus-token %PUSHPLUS_TOKEN%"
    if not "%PUSHPLUS_TITLE%"=="" set "NOTIFY_ARGS=%NOTIFY_ARGS% --pushplus-title %PUSHPLUS_TITLE%"
    if not "%PUSHPLUS_MAIL%"=="" set "NOTIFY_ARGS=%NOTIFY_ARGS% --pushplus-mail %PUSHPLUS_MAIL%"
  )
)

echo [%date% %time%] stoploss start >> logs\stoploss.log
set RETRIES=2
:try_stoploss
.venv\Scripts\python.exe -m quant_etf_rotation.trading.run_trading stoploss %PLACE_ARGS% %NOTIFY_ARGS% >> logs\stoploss.log 2>&1
if errorlevel 1 (
  set /a RETRIES-=1
  if %RETRIES% gtr 0 (
    echo [%date% %time%] stoploss failed, retrying... >> logs\stoploss.log
    timeout /t 5 /nobreak >nul
    goto try_stoploss
  )
)
echo [%date% %time%] stoploss end >> logs\stoploss.log
