@echo off
chcp 65001 >nul
schtasks /Change /TN "ETF轮动信号" /SD 2026/01/05
schtasks /Query /TN "ETF轮动信号" /V /FO LIST
pause
