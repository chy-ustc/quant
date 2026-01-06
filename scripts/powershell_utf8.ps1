$ErrorActionPreference = "Stop"

# Windows PowerShell 5.1 / Tabby 常见：UTF-8 文件被当成 ANSI 读，或控制台输出编码不是 UTF-8。
# 这个脚本只影响“当前会话”；建议用 dot-source：`. scripts/powershell_utf8.ps1`

try {
    chcp 65001 | Out-Null
} catch {
    # 某些环境没有 chcp（或不是传统控制台），忽略即可
}

try {
    $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
    [Console]::InputEncoding = $utf8NoBom
    [Console]::OutputEncoding = $utf8NoBom
    $OutputEncoding = $utf8NoBom
} catch {
    # 避免阻断脚本执行
}

