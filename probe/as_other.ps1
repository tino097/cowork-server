# Run a PowerShell script as the second standard account "other".
# Dot-source this file, then: Invoke-AsOther -Name plant -Script '...'
# Needs $env:OTHER_PASSWORD (masked in the job log) and C:\probe-out writable by Everyone.
function Invoke-AsOther {
    param([Parameter(Mandatory)] [string] $Name, [Parameter(Mandatory)] [string] $Script)
    $out = "C:\probe-out\other-$Name.txt"
    $file = "C:\probe-out\other-$Name.ps1"
    Set-Content -LiteralPath $file -Value ("whoami`n" + $Script) -Encoding UTF8
    $secure = ConvertTo-SecureString $env:OTHER_PASSWORD -AsPlainText -Force
    $cred = [System.Management.Automation.PSCredential]::new("$env:COMPUTERNAME\other", $secure)
    $p = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -ArgumentList @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $file) `
        -Credential $cred -WorkingDirectory 'C:\probe-out' -LoadUserProfile `
        -RedirectStandardOutput $out -RedirectStandardError "$out.err" -Wait -PassThru
    Write-Host "----- as other: $Name (exit $($p.ExitCode))"
    Get-Content -LiteralPath $out -ErrorAction SilentlyContinue | Write-Host
    Get-Content -LiteralPath "$out.err" -ErrorAction SilentlyContinue | Write-Host
}

# Script text that reads each path as the account running it and prints
# READ with the first line, or DENIED with the error type.
function Get-ReadScript {
    param([Parameter(Mandatory)] [string[]] $Paths)
    $list = ($Paths | ForEach-Object { "'" + $_.Replace("'", "''") + "'" }) -join ', '
    return @"
foreach (`$p in @($list)) {
  try { `$c = Get-Content -LiteralPath `$p -Raw -ErrorAction Stop; "READ   `$p -> `$((`$c -split "``n")[0])" }
  catch { "DENIED `$p -> `$(`$_.Exception.GetType().Name)" }
}
"@
}
