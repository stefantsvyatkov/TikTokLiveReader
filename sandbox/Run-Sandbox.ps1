<#
.SYNOPSIS
    Runs a scenario of the add-on in real NVDA inside a Windows Sandbox that stays open between runs.

.DESCRIPTION
    Adapted from BST Radio's Windows\sandbox\Run-Sandbox.ps1. The first run starts Windows Sandbox
    minimized without taking the focus, with SandboxAgent.ps1 as its logon command; later runs reuse
    it. Every run stages the add-on, the driver and the fixtures to artifacts\sandbox, sends one
    request per NVDA version and prints each run's results (artifacts\sandbox-runs\<id>).
    The agent mutes every sound device of the sandbox before each run, and this script holds the
    sandbox's sessions in the host's mixer at volume 0, muted, from its start and through every run.

.PARAMETER Scenario
    A scenario of driver.py (default "smoke").

.PARAMETER Nvda
    NVDA versions to run on; each needs artifacts\sandbox\nvda\nvda_<version>.exe.

.PARAMETER Recording
    The recording the replaying TikTok client plays (a file in artifacts\sandbox\fixtures).

.PARAMETER Pace
    Scales the recording's pauses (1 = as recorded).

.PARAMETER Stop
    Close the sandbox.

.EXAMPLE
    .\sandbox\Run-Sandbox.ps1
    .\sandbox\Run-Sandbox.ps1 -Nvda 2026.2 -Scenario smoke
    .\sandbox\Run-Sandbox.ps1 -Stop
#>
[CmdletBinding()]
param(
    [string]$Scenario = "smoke",
    [string[]]$Nvda = @("2026.1.1", "2026.2", "2026.3.3"),
    [string]$Recording = "smoke.jsonl",
    [string]$Pace = "1",
    [switch]$Stop,
    [int]$TimeoutMinutes = 10
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$stage = Join-Path $repo "artifacts\sandbox"
$runs = Join-Path $repo "artifacts\sandbox-runs"
$heartbeat = Join-Path $runs "heartbeat.txt"
$sandboxExe = Join-Path $env:windir "System32\WindowsSandbox.exe"

# The sandbox's sound muted in the host's own mixer too, whatever is done inside (BST Radio's shared Sandbox.psm1,
# 3530c61: JAWS turned its sandbox's device back on). docs/dev/testing.md, "Silence".
if (-not ("TikTokSandboxHostAudio" -as [type])) {
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class TikTokSandboxHostAudio
{
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] private class MMDeviceEnumerator { }

    [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator
    {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollection devices);
    }

    [Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceCollection
    {
        [PreserveSig] int GetCount(out int count);
        [PreserveSig] int Item(int index, out IMMDevice device);
    }

    [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice
    {
        [PreserveSig] int Activate(ref Guid iid, int context, IntPtr parameters, [MarshalAs(UnmanagedType.IUnknown)] out object instance);
    }

    [Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionManager2
    {
        [PreserveSig] int GetAudioSessionControl(IntPtr sessionGuid, int flags, out IntPtr control);
        [PreserveSig] int GetSimpleAudioVolume(IntPtr sessionGuid, int flags, out IntPtr volume);
        [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator sessions);
    }

    [Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionEnumerator
    {
        [PreserveSig] int GetCount(out int count);
        [PreserveSig] int GetSession(int index, out IAudioSessionControl2 session);
    }

    [Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionControl2
    {
        [PreserveSig] int GetState(out int state);
        [PreserveSig] int GetDisplayName(out IntPtr name);
        [PreserveSig] int SetDisplayName(IntPtr name, IntPtr context);
        [PreserveSig] int GetIconPath(out IntPtr path);
        [PreserveSig] int SetIconPath(IntPtr path, IntPtr context);
        [PreserveSig] int GetGroupingParam(out Guid grouping);
        [PreserveSig] int SetGroupingParam(IntPtr grouping, IntPtr context);
        [PreserveSig] int RegisterAudioSessionNotification(IntPtr notifications);
        [PreserveSig] int UnregisterAudioSessionNotification(IntPtr notifications);
        [PreserveSig] int GetSessionIdentifier(out IntPtr identifier);
        [PreserveSig] int GetSessionInstanceIdentifier(out IntPtr identifier);
        [PreserveSig] int GetProcessId(out uint processId);
    }

    [Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface ISimpleAudioVolume
    {
        [PreserveSig] int SetMasterVolume(float level, ref Guid context);
        [PreserveSig] int GetMasterVolume(out float level);
        [PreserveSig] int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, ref Guid context);
        [PreserveSig] int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
    }

    // Every session of these processes on the host's playback devices at volume 0 and muted; one line per session,
    // as it was and as it is. Every COM object let go of at once: called every second through a run.
    public static string Mute(int[] processIds)
    {
        var report = new StringBuilder();
        var enumerator = (IMMDeviceEnumerator)new MMDeviceEnumerator();
        IMMDeviceCollection devices = null;
        try
        {
            if (enumerator.EnumAudioEndpoints(0, 1, out devices) != 0) { return "no device list"; }
            int count;
            devices.GetCount(out count);
            for (var index = 0; index < count; index++)
            {
                IMMDevice device = null;
                object instance = null;
                IAudioSessionEnumerator sessions = null;
                try
                {
                    var iid = new Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F");
                    if (devices.Item(index, out device) != 0 || device.Activate(ref iid, 23, IntPtr.Zero, out instance) != 0) { continue; }
                    if (((IAudioSessionManager2)instance).GetSessionEnumerator(out sessions) != 0) { continue; }
                    int sessionCount;
                    sessions.GetCount(out sessionCount);
                    for (var number = 0; number < sessionCount; number++)
                    {
                        IAudioSessionControl2 session = null;
                        try
                        {
                            if (sessions.GetSession(number, out session) != 0 || session == null) { continue; }
                            uint processId;
                            session.GetProcessId(out processId);
                            if (Array.IndexOf(processIds, (int)processId) < 0) { continue; }
                            int state;
                            session.GetState(out state);
                            var volume = (ISimpleAudioVolume)session;
                            bool wasMuted;
                            float wasLevel;
                            volume.GetMute(out wasMuted);
                            volume.GetMasterVolume(out wasLevel);
                            var none = Guid.Empty;
                            volume.SetMasterVolume(0f, ref none);
                            volume.SetMute(true, ref none);
                            bool muted;
                            float level;
                            volume.GetMute(out muted);
                            volume.GetMasterVolume(out level);
                            report.AppendLine("device " + index + ", process " + processId + ", " + (state == 1 ? "active" : "inactive")
                                + ": was muted " + wasMuted + ", volume " + wasLevel.ToString("0.00") + "; now muted " + muted
                                + ", volume " + level.ToString("0.00"));
                        }
                        finally { Release(session); }
                    }
                }
                finally
                {
                    Release(sessions);
                    Release(instance);
                    Release(device);
                }
            }
        }
        finally
        {
            Release(devices);
            Release(enumerator);
        }

        return report.ToString();
    }

    private static void Release(object instance)
    {
        if (instance != null && Marshal.IsComObject(instance)) { Marshal.ReleaseComObject(instance); }
    }
}
"@
}

function Set-SandboxHostSilent {
    $ids = @(Get-Process -Name "WindowsSandbox*" -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
    if ($ids.Count -eq 0) { return "" }
    try { return [TikTokSandboxHostAudio]::Mute([int[]]$ids) } catch { return "not muted: $($_.Exception.Message)" }
}

function Test-AgentAlive {
    if (-not (Get-Process -Name "vmmemWindowsSandbox" -ErrorAction SilentlyContinue)) { return $false }
    if (-not (Test-Path $heartbeat)) { return $false }
    return ((Get-Date) - (Get-Item $heartbeat).LastWriteTime).TotalSeconds -lt 20
}

if ($Stop) {
    Get-Process -Name "WindowsSandboxRemoteSession", "WindowsSandboxClient" -ErrorAction SilentlyContinue | Stop-Process -Force
    Write-Host "Windows Sandbox closed."
    return
}

if (-not (Test-Path $sandboxExe)) { throw "Windows Sandbox is not turned on (Windows Features)." }
New-Item -ItemType Directory -Force -Path $stage, $runs, (Join-Path $stage "fixtures") | Out-Null

# ---- Stage ------------------------------------------------------------------------

$addon = Join-Path $stage "addon"
if (Test-Path $addon) { Remove-Item $addon -Recurse -Force }
robocopy (Join-Path $repo "addon") $addon /E /NFL /NDL /NJH /NJS /NP `
    /XD "__pycache__" "bin" /XF "*.pyc" "config.ini" "positions.json" "speechbuffer.json" | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Staging the add-on failed (robocopy $LASTEXITCODE)." }

$driver = Join-Path $stage "driver"
New-Item -ItemType Directory -Force -Path $driver | Out-Null
Copy-Item (Join-Path $PSScriptRoot "driver.py"), (Join-Path $PSScriptRoot "replay_client.py") $driver -Force
Copy-Item (Join-Path $PSScriptRoot "SandboxAgent.ps1") $stage -Force
foreach ($name in "probe", "secure_probe") {
    $probe = Join-Path $stage $name
    if (Test-Path $probe) { Remove-Item $probe -Recurse -Force }
    Copy-Item (Join-Path $PSScriptRoot $name) $probe -Recurse
}
# FFmpeg serving the recording scenario's stream inside the sandbox (the add-on downloads its own).
$ffmpeg = Join-Path $repo "artifacts\tools\ffmpeg\ffmpeg.exe"
if ((Test-Path $ffmpeg) -and -not (Test-Path (Join-Path $stage "tools\ffmpeg.exe"))) {
    New-Item -ItemType Directory -Force -Path (Join-Path $stage "tools") | Out-Null
    Copy-Item $ffmpeg (Join-Path $stage "tools\ffmpeg.exe")
}
if (-not (Test-Path (Join-Path $stage "python313\python.exe"))) {
    Copy-Item (Join-Path $repo "artifacts\tools\python313") (Join-Path $stage "python313") -Recurse
}
if ($Recording -and -not (Test-Path (Join-Path $stage "fixtures\$Recording"))) {
    throw "No recording $Recording in $stage\fixtures (tools\make_fixtures.py writes the synthetic ones)."
}
foreach ($version in $Nvda) {
    if (-not (Test-Path (Join-Path $stage "nvda\nvda_$version.exe"))) { throw "No installer for NVDA $version in $stage\nvda." }
}

# ---- Start the sandbox once ----------------------------------------------------------

if (-not (Test-AgentAlive)) {
    if (Get-Process -Name "vmmemWindowsSandbox" -ErrorAction SilentlyContinue) {
        throw "A Windows Sandbox without this agent is running (another project's?). Close it first."
    }

    Remove-Item $heartbeat -Force -ErrorAction SilentlyContinue
    $configuration = @"
<Configuration>
  <VGpu>Disable</VGpu>
  <Networking>Enable</Networking>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <AudioInput>Disable</AudioInput>
  <VideoInput>Disable</VideoInput>
  <MemoryInMB>4096</MemoryInMB>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>$stage</HostFolder>
      <SandboxFolder>C:\Stage</SandboxFolder>
      <ReadOnly>true</ReadOnly>
    </MappedFolder>
    <MappedFolder>
      <HostFolder>$runs</HostFolder>
      <SandboxFolder>C:\Runs</SandboxFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\Stage\SandboxAgent.ps1</Command>
  </LogonCommand>
</Configuration>
"@
    $configurationPath = Join-Path $stage "TikTokLiveReader.wsb"
    Set-Content -Path $configurationPath -Value $configuration -Encoding UTF8

    Add-Type -Namespace TikTokSandbox -Name Native -MemberDefinition @"
[System.Runtime.InteropServices.DllImport("user32.dll")]
public static extern bool ShowWindowAsync(System.IntPtr window, int command);
[System.Runtime.InteropServices.DllImport("user32.dll")]
public static extern bool IsIconic(System.IntPtr window);
"@

    function Hide-SandboxWindow {
        foreach ($session in Get-Process -Name "WindowsSandboxRemoteSession", "WindowsSandboxClient" -ErrorAction SilentlyContinue) {
            $window = $session.MainWindowHandle
            if ($window -ne [IntPtr]::Zero -and -not [TikTokSandbox.Native]::IsIconic($window)) {
                # 7 is SW_SHOWMINNOACTIVE: minimized, and the focus stays where it was.
                [TikTokSandbox.Native]::ShowWindowAsync($window, 7) | Out-Null
            }
        }
    }

    Write-Host "Starting Windows Sandbox (minimized; it stays open for later runs)..."
    Start-Process -FilePath $sandboxExe -ArgumentList "`"$configurationPath`""
    $deadline = (Get-Date).AddMinutes(4)
    while (-not (Test-AgentAlive)) {
        if ((Get-Date) -gt $deadline) { throw "The sandbox agent did not start." }
        Hide-SandboxWindow
        $null = Set-SandboxHostSilent
        Start-Sleep -Milliseconds 300
    }
    for ($i = 0; $i -lt 20; $i++) {
        Hide-SandboxWindow
        $null = Set-SandboxHostSilent
        Start-Sleep -Milliseconds 300
    }
}
else {
    $null = Set-SandboxHostSilent
}

# ---- Run, one NVDA version after the other ----------------------------------------------

# Only the latest call's results are kept.
Get-ChildItem $runs -Directory | Remove-Item -Recurse -Force
$failed = 0
foreach ($version in $Nvda) {
    $id = (Get-Date -Format "yyyyMMdd-HHmmss") + "-$version"
    $temporary = Join-Path $runs "request.tmp"
    Set-Content -Path $temporary -Value @($id, $version, $Scenario, $Recording, $Pace) -Encoding Ascii
    Move-Item $temporary (Join-Path $runs "request.txt") -Force

    $results = Join-Path $runs $id
    $done = Join-Path $results "done.txt"
    $deadline = (Get-Date).AddMinutes($TimeoutMinutes)
    Write-Host "NVDA $version, scenario $Scenario ($id)..."
    # Any session of the sandbox found unmuted in the host's mixer goes to host-audio.txt ("active" if it was playing).
    $unmuted = New-Object System.Collections.Generic.List[string]
    while (-not (Test-Path $done)) {
        if ((Get-Date) -gt $deadline) { Write-Warning "Timed out. Partial results: $results"; $failed++; break }
        foreach ($line in ((Set-SandboxHostSilent) -split "`r?`n")) {
            if ($line -match "was muted False|not muted") { $unmuted.Add("$(Get-Date -Format HH:mm:ss) $line") }
        }
        Start-Sleep -Seconds 1
    }
    if (Test-Path $results) {
        $hostAudio = if ($unmuted.Count -gt 0) { @("Found unmuted in the host's mixer and muted:") + $unmuted }
            else { "Nothing of the sandbox was found unmuted in the host's mixer." }
        Set-Content -LiteralPath (Join-Path $results "host-audio.txt") -Value $hostAudio
        if ($unmuted.Count -gt 0) { Write-Warning "The sandbox was unmuted in the host's mixer: $results\host-audio.txt" }
    }
    if (-not (Test-Path $done)) { continue }

    $code = [int]((Get-Content $done -Raw).Trim())
    if ($code -ne 0) { $failed++ }
    $summary = Join-Path $results "results.txt"
    if (Test-Path $summary) { Get-Content $summary -Encoding UTF8 | Write-Host }
    else { Get-Content (Join-Path $results "console.txt"), (Join-Path $results "console.err.txt") -ErrorAction SilentlyContinue | Write-Host }
    Write-Host ""
}

Write-Host "Results: $runs"
exit $failed
