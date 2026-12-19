<#
.SYNOPSIS
    VM ONLY. Points an adapter at a DNS server that does not exist, to test FIX-NET-02.

.DESCRIPTION
    Refuses to run unless Windows reports that it is a virtual machine
    (Hyper-V, VirtualBox or VMware). Prints the current DNS settings first so
    they can be put back by hand if needed.

    Run in an administrator PowerShell inside the VM:
        powershell -ExecutionPolicy Bypass -File tests\vm\vm_break_dns.ps1 -Adapter "Ethernet"
#>
param([Parameter(Mandatory = $true)][string]$Adapter)
$ErrorActionPreference = "Stop"

$model = (Get-CimInstance Win32_ComputerSystem).Model
if ($model -notmatch "Virtual|VMware|KVM|QEMU") {
    Write-Error "This computer reports model '$model', which is not a virtual machine. Refusing to change DNS."
    exit 1
}
Write-Host "Model: $model (virtual machine) - continuing."
Write-Host "Current DNS settings of '$Adapter':"
Get-DnsClientServerAddress -InterfaceAlias $Adapter -AddressFamily IPv4 | Format-List InterfaceAlias, ServerAddresses
Set-DnsClientServerAddress -InterfaceAlias $Adapter -ServerAddresses "10.255.255.1"
Write-Host "DNS of '$Adapter' now points at 10.255.255.1 (nothing answers there)."
Write-Host "Next: python -m smart_pc_diag scan   then   fix F-NNNN"
