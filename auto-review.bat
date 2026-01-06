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

set "REVIEW_TIME=%REVIEW_TIME%"
if "%REVIEW_TIME%"=="" set "REVIEW_TIME=15:30"

set "REVIEW_LLM_PROVIDER=%REVIEW_LLM_PROVIDER%"
if "%REVIEW_LLM_PROVIDER%"=="" set "REVIEW_LLM_PROVIDER=openai_chat"

echo [%date% %time%] review start >> logs\review.log
set RETRIES=3
:try_review
.venv\Scripts\python.exe -m quant_etf_rotation.trading.run_review --wait --review-time "%REVIEW_TIME%" --llm --llm-provider "%REVIEW_LLM_PROVIDER%" >> logs\review.log 2>&1
if errorlevel 1 (
  set /a RETRIES-=1
  if %RETRIES% gtr 0 (
    echo [%date% %time%] review failed, retrying... >> logs\review.log
    timeout /t 10 /nobreak >nul
    goto try_review
  )
)
echo [%date% %time%] review end >> logs\review.log
