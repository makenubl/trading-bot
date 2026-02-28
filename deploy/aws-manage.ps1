$keyPath = "$env:USERPROFILE\.ssh\trading-bot-key.pem"
$instanceIp = "13.212.25.154"

function SSH-Bot {
    param([string]$Command = "")
    if ($Command) {
        ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -i $keyPath ubuntu@$instanceIp $Command
    } else {
        ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -i $keyPath ubuntu@$instanceIp
    }
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Trading Bot AWS Management Console" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Instance IP:  $instanceIp" -ForegroundColor Green
Write-Host "Dashboard:    http://${instanceIp}:5001" -ForegroundColor Green
Write-Host "SSH Key:      $keyPath" -ForegroundColor Green
Write-Host ""
Write-Host "Quick Commands:" -ForegroundColor Yellow
Write-Host "  SSH-Bot                                    # Interactive SSH"
Write-Host "  SSH-Bot 'sudo systemctl status trading-bot'  # Bot status"
Write-Host "  SSH-Bot 'tail -50 /opt/trading-bot/logs/trading_bot.log'  # Logs"
Write-Host "  SSH-Bot 'sudo systemctl restart trading-bot'  # Restart bot"
Write-Host "  SSH-Bot 'sudo systemctl stop trading-bot'     # Stop bot"
Write-Host ""
