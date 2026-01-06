# Claude Code task completion notification
# Windows Toast notification

param(
    [string]$Title = "Claude Code",
    [string]$Message = "Task completed"
)

Add-Type -AssemblyName System.Windows.Forms

$balloon = New-Object System.Windows.Forms.NotifyIcon
$balloon.Icon = [System.Drawing.SystemIcons]::Information
$balloon.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info
$balloon.BalloonTipTitle = $Title
$balloon.BalloonTipText = $Message
$balloon.Visible = $true

$balloon.ShowBalloonTip(5000)

Start-Sleep -Milliseconds 500

$balloon.Dispose()
