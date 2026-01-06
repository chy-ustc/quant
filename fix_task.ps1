$taskName = "ETF$([char]0x8F6E)$([char]0x52A8)$([char]0x4FE1)$([char]0x53F7)" # ETF轮动信号
$runAt = "14:18"

# Replace triggers with a single daily trigger (this removes one-off triggers too).
$trigger = New-ScheduledTaskTrigger -Daily -At $runAt
Set-ScheduledTask -TaskName $taskName -Trigger $trigger | Out-Null

Get-ScheduledTask -TaskName $taskName | Get-ScheduledTaskInfo | Format-List *
