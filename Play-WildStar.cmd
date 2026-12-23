@echo off
cd /d "C:\Program Files\Wildstar\Client64"
set "BEZGELOR_ARGS=/auth 127.0.0.1 /authNc 127.0.0.1 /lang en /patcher 127.0.0.1 /SettingsKey WildStar /realmDataCenterId 9"
set "BEZGELOR_SELF=%~f0"
powershell.exe -ExecutionPolicy Bypass -NoProfile -Command "$s = [IO.File]::ReadAllText($env:BEZGELOR_SELF); $i = $s.IndexOf([string][char]10 + '#BEZGELOR#'); Invoke-Expression $s.Substring($i + 11)"
if errorlevel 1 pause
exit /b
#BEZGELOR#
# Bezgelor launcher for Windows. Edit the two lines above: "cd /d" names the Client64 folder of your
# client, BEZGELOR_ARGS the game's options (/lang en, de or fr). The rest runs in PowerShell.
#
# 1. The file times in Patch. Patch\Patch.index lists the client's .index files with their size, SHA-1
#    and last-write time. If a listed file differs in size, or its time by more than 2 seconds,
#    WildStar64.exe opens the old NCSOFT patcher instead of the game ("failed to connect to the patch
#    server"). A copy through a zip or 7z archive changes those times. Where size and checksum match the
#    list, the time is set back to the listed one; nothing else is ever changed.
# 2. The game is started with CreateProcess and its options as the whole command line: WildStar64.exe
#    reads the first word as /auth, and any other first word starts the 32-bit launcher instead.

$ErrorActionPreference = 'Stop'

function Repair-PatchTimes {
    $patch = Join-Path (Split-Path -Parent (Get-Location).Path) 'Patch'
    $idx = Join-Path $patch 'Patch.index'
    if (-not (Test-Path -LiteralPath $idx -PathType Leaf)) {
        Write-Host "No Patch\Patch.index next to Client64: the client is incomplete. Copy the whole WildStar folder, Patch included."
        return $false
    }
    $d = [IO.File]::ReadAllBytes($idx)
    if ($d.Length -lt 0x230 -or [Text.Encoding]::ASCII.GetString($d, 0, 4) -ne 'KCAP') {
        Write-Host 'Patch\Patch.index was not understood; the file times were not checked.'
        return $true
    }
    $table = [int64][BitConverter]::ToUInt64($d, 0x218)
    $count = [int64][BitConverter]::ToUInt64($d, 0x220)
    $aidx = [int64][BitConverter]::ToUInt64($d, 0x228)
    if ($count -gt [int64]($d.Length / 16) -or $aidx -ge $count -or ($table + 16 * $count) -gt $d.Length) {
        Write-Host 'Patch\Patch.index was not understood; the file times were not checked.'
        return $true
    }
    $a = [int64][BitConverter]::ToUInt64($d, [int]($table + 16 * $aidx))
    if ($a + 16 -gt $d.Length -or [Text.Encoding]::ASCII.GetString($d, [int]$a, 4) -ne 'XDIA') {
        Write-Host 'Patch\Patch.index was not understood; the file times were not checked.'
        return $true
    }
    $rootBlock = [int64][BitConverter]::ToUInt32($d, [int]($a + 12))
    if ($rootBlock -ge $count) { Write-Host 'Patch\Patch.index was not understood; the file times were not checked.'; return $true }
    $root = [int64][BitConverter]::ToUInt64($d, [int]($table + 16 * $rootBlock))
    $ndirs = [int64][BitConverter]::ToUInt32($d, [int]$root)
    $nfiles = [int64][BitConverter]::ToUInt32($d, [int]($root + 4))
    $ent = $root + 8 + 8 * $ndirs
    $names = $ent + 56 * $nfiles
    if ($names -gt $d.Length) { Write-Host 'Patch\Patch.index was not understood; the file times were not checked.'; return $true }

    $sha1 = [Security.Cryptography.SHA1]::Create()
    $denied = 0
    for ($n = 0; $n -lt $nfiles; $n++) {
        $o = $ent + 56 * $n
        $nameOff = [int64][BitConverter]::ToUInt32($d, [int]$o)
        $ftime = [BitConverter]::ToInt64($d, [int]($o + 8))
        $size = [int64][BitConverter]::ToUInt64($d, [int]($o + 16))
        $want = [BitConverter]::ToString($d, [int]($o + 32), 20)
        $start = $names + $nameOff
        if ($start -ge $d.Length) { continue }
        $end = [Array]::IndexOf($d, [byte]0, [int]$start)
        if ($end -lt 0) { $end = $d.Length }
        $name = [Text.Encoding]::ASCII.GetString($d, [int]$start, [int]($end - $start))

        # Only a plain NAME.index in the Patch folder: no path, no "..", never a link.
        if ($name -notmatch '^[A-Za-z0-9_-][A-Za-z0-9_.-]*\.index$' -or $name.Contains('..')) { continue }
        $path = Join-Path $patch $name
        # Patch.index lists every language's files; a client has only its own. Absent is not wrong.
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        $file = Get-Item -LiteralPath $path -Force
        if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        if ($file.Length -ne $size) {
            Write-Host "Patch\$name is not the file Patch.index lists ($($file.Length) bytes, the list says $size). Copy it again from the original client."
            continue
        }
        $listed = [DateTime]::FromFileTimeUtc($ftime)
        if ([Math]::Abs(($file.LastWriteTimeUtc - $listed).TotalSeconds) -le 2) { continue }
        $stream = [IO.File]::OpenRead($path)
        try { $have = [BitConverter]::ToString($sha1.ComputeHash($stream)) } finally { $stream.Dispose() }
        if ($have -ne $want) {
            Write-Host "Patch\$name is not the file Patch.index lists (its checksum differs). Copy it again from the original client."
            continue
        }
        try {
            $file.LastWriteTimeUtc = $listed
            Write-Host "Patch\${name}: file time set back to the one Patch.index lists."
        } catch {
            $denied++
        }
    }
    if ($denied -gt 0) {
        Write-Host "$denied file time(s) in Patch could not be set back (access denied): the game would open the old patcher."
        Write-Host 'Run this launcher once as administrator (right-click, Run as administrator), or move the WildStar folder out of Program Files.'
        return $false
    }
    return $true
}

if (-not (Test-Path -LiteralPath 'WildStar64.exe' -PathType Leaf)) {
    Write-Host "WildStar64.exe is not in $((Get-Location).Path). Edit the cd /d line of this launcher: it must name the Client64 folder of your client."
    exit 1
}

if (-not (Repair-PatchTimes)) { exit 1 }

Add-Type @'
using System;
using System.Runtime.InteropServices;
public class PL {
    [StructLayout(LayoutKind.Sequential)] public struct SI { public int cb; public string a,b,c; public int d,e,f,g,h,i,j,k; public short l,m; public IntPtr n,o,p,q; }
    [StructLayout(LayoutKind.Sequential)] public struct PI { public IntPtr a,b; public int c,d; }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] public static extern bool CreateProcess(string a, string b, IntPtr c, IntPtr d, bool e, uint f, IntPtr g, string h, ref SI i, out PI j);
    public static bool Run(string exe, string args) { SI si = new SI(); si.cb = Marshal.SizeOf(si); PI pi; return CreateProcess(exe, args, IntPtr.Zero, IntPtr.Zero, false, 0, IntPtr.Zero, null, ref si, out pi); }
}
'@
if (-not [PL]::Run((Join-Path (Get-Location).Path 'WildStar64.exe'), $env:BEZGELOR_ARGS)) {
    Write-Host 'WildStar64.exe could not be started.'
    exit 1
}
