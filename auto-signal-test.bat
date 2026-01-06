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

set "SIGNAL_MODE=%SIGNAL_MODE%"
if "%SIGNAL_MODE%"=="" set "SIGNAL_MODE=jq"

echo [%date% %time%] test-signal start >> logs\signal_test.log
set RETRIES=3
:try_test_signal
set "NOTIFY_ARGS="
set "TOPN_ARGS="
if /i "%TRADING_NOTIFY_WEBHOOK_FORMAT%"=="pushplus" (
  if not "%PUSHPLUS_TOKEN%"=="" (
    set "NOTIFY_ARGS=--notify-format pushplus --pushplus-token %PUSHPLUS_TOKEN%"
    if not "%PUSHPLUS_TITLE%"=="" set "NOTIFY_ARGS=%NOTIFY_ARGS% --pushplus-title %PUSHPLUS_TITLE%"
    if not "%PUSHPLUS_MAIL%"=="" set "NOTIFY_ARGS=%NOTIFY_ARGS% --pushplus-mail %PUSHPLUS_MAIL%"
    set "TOPN_ARGS=--topn 2"
  )
)
.venv\Scripts\python.exe -m quant_etf_rotation.trading.run_trading signal --signal-mode "%SIGNAL_MODE%" %TOPN_ARGS% %NOTIFY_ARGS% >> logs\signal_test.log 2>&1
if errorlevel 1 (
  set /a RETRIES-=1
  if %RETRIES% gtr 0 (
    echo [%date% %time%] test-signal failed, retrying... >> logs\signal_test.log
    timeout /t 10 /nobreak >nul
    goto try_test_signal
  )
)
echo [%date% %time%] test-signal end >> logs\signal_test.log
