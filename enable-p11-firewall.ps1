$ErrorActionPreference = "Stop"
$ruleName = "Zhiji P11 HTTPS 8443"
$existing = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
if ($existing) {
    $existing | Remove-NetFirewallRule
}
New-NetFirewallRule `
    -DisplayName $ruleName `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort 8443 `
    -Profile Public `
    -RemoteAddress LocalSubnet
Get-NetFirewallRule -DisplayName $ruleName | Get-NetFirewallPortFilter
