@echo off
title PUBG 120 FPS - Auto Setup (finds the game by itself)
setlocal EnableExtensions
echo.
echo ==================================================
echo    PUBG 120 FPS - AUTO SETUP
echo    Finds GameLoop + PUBG by itself.
echo    No Python needed. Works on any PC.
echo ==================================================
echo.
echo STEP 1: Applying the quality setup now.
echo         (GameLoop will be closed by itself if open.)
echo.
set "SELF=%~f0"
set "PKGDIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$l=Get-Content -LiteralPath $env:SELF; $i=[array]::IndexOf($l,'#__PS1__'); if($i -lt 0){exit 1}; $s=$l[($i+1)..($l.Count-1)] -join [Environment]::NewLine; $p=Join-Path $env:TEMP 'pubg120_auto.ps1'; Set-Content -LiteralPath $p -Value $s -Encoding UTF8; & $p -Phase 1"
if errorlevel 1 goto ERR
echo.
echo STEP 2: Open GameLoop, wait until PUBG is fully loaded,
echo         then come back here and press any key.
pause >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "$l=Get-Content -LiteralPath $env:SELF; $i=[array]::IndexOf($l,'#__PS1__'); if($i -lt 0){exit 1}; $s=$l[($i+1)..($l.Count-1)] -join [Environment]::NewLine; $p=Join-Path $env:TEMP 'pubg120_auto.ps1'; Set-Content -LiteralPath $p -Value $s -Encoding UTF8; & $p -Phase 2"
echo.
echo ==================================================
echo  DONE. In PUBG set: Graphics = HD (or HDR),
echo  Frame Rate = 120, AA/Shadows = Off.
echo ==================================================
pause
exit /b 0

:ERR
echo.
echo ERROR - read the message above.
pause
exit /b 1

#__PS1__
param([int]$Phase = 1)

function Say($m) { Write-Host ("  " + $m) }

# -------------------------------------------------
# PHASE 2: Android settings via ADB (optional)
# -------------------------------------------------
if ($Phase -eq 2) {
    $adb = $null
    foreach ($c in @((Join-Path $env:PKGDIR 'adb.exe'),
                     (Join-Path $env:USERPROFILE 'Desktop\platform-tools\adb.exe'),
                     (Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe'),
                     'C:\platform-tools\adb.exe',
                     'C:\Program Files\platform-tools\adb.exe')) {
        if ($c -and (Test-Path -LiteralPath $c)) { $adb = $c; break }
    }
    if (-not $adb) {
        $g = Get-Command adb.exe -ErrorAction SilentlyContinue
        if ($g) { $adb = $g.Source }
    }
    if (-not $adb) {
        Say "ADB not found - Android step skipped (it is optional)."
        Say "Put adb.exe next to this file to enable it."
        exit 0
    }
    Say ("ADB: " + $adb)
    & $adb connect 127.0.0.1:5555 2>$null | Out-Null
    $dev = $null
    foreach ($d in @('emulator-5554', '127.0.0.1:5555')) {
        & $adb -s $d get-state 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $dev = $d; break }
    }
    if (-not $dev) {
        Say "Emulator not connected - Android step skipped."
        Say "Open GameLoop + PUBG first, then run this file again."
        exit 0
    }
    Say ("Device: " + $dev)
    & $adb -s $dev shell wm density 320
    & $adb -s $dev shell settings put secure long_press_timeout 250
    & $adb -s $dev shell settings put secure multi_press_timeout 250
    & $adb -s $dev shell settings put system touch.pressure.scale 0.001
    & $adb -s $dev shell cmd activity trim-caches 4G
    Say "Verify:"
    & $adb -s $dev shell wm density
    & $adb -s $dev shell settings get secure long_press_timeout
    exit 0
}

# =========================================================
# PHASE 1: find paths, then apply the quality setup
# =========================================================

# ---- generic path helpers (shared by dll + db search) ----
$script:roots = @()
function Add-Root([string]$p) {
    if ([string]::IsNullOrWhiteSpace($p)) { return }
    try { $p = [IO.Path]::GetFullPath($p.Trim().Trim('"')).TrimEnd('\') } catch { return }
    if ($p.Length -lt 4) { return }
    if ($script:roots -notcontains $p) { $script:roots += $p }
}
function Get-UpDirs([string]$p, [int]$levels) {
    $out = @()
    try { $p = [IO.Path]::GetFullPath($p.Trim().Trim('"')) } catch { return $out }
    if (Test-Path -LiteralPath $p -PathType Leaf) { $p = [IO.Path]::GetDirectoryName($p) }
    for ($i = 0; $i -lt $levels -and $p; $i++) {
        $out += $p
        $par = [IO.Path]::GetDirectoryName($p)
        if ($par -eq $p) { break }
        $p = $par
    }
    return $out
}

# 1) usual install folders
if ($env:ProgramFiles) { Add-Root (Join-Path $env:ProgramFiles 'Tencent\GameLoop') }
if (${env:ProgramFiles(x86)}) { Add-Root (Join-Path ${env:ProgramFiles(x86)} 'Tencent\GameLoop') }

# 2) the profile data folder (Configs.db lives here)
Add-Root (Join-Path $env:APPDATA 'Tencent\GameLoop')
Add-Root (Join-Path $env:LOCALAPPDATA 'Tencent\GameLoop')

# 3) registry: where GameLoop says it is
foreach ($hk in @('HKLM:\SOFTWARE\Tencent\GameLoop', 'HKLM:\SOFTWARE\WOW6432Node\Tencent\GameLoop',
                  'HKCU:\Software\Tencent\GameLoop', 'HKLM:\SOFTWARE\Tencent\Androws',
                  'HKLM:\SOFTWARE\WOW6432Node\Tencent\Androws', 'HKCU:\Software\Tencent\Androws',
                  'HKLM:\SOFTWARE\Tencent\MobileGamePC', 'HKLM:\SOFTWARE\WOW6432Node\Tencent\MobileGamePC')) {
    $k = Get-Item -Path $hk -ErrorAction SilentlyContinue
    if ($k) {
        foreach ($n in $k.GetValueNames()) {
            $v = [string]($k.GetValue($n))
            if ($v -match '[\\/]') {
                Add-Root $v
                foreach ($u in (Get-UpDirs $v 3)) { Add-Root $u }
            }
        }
    }
}

# 4) Windows "Installed apps" entries
$uk = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*')
foreach ($e in (Get-ItemProperty -Path $uk -ErrorAction SilentlyContinue)) {
    $dn = [string]$e.DisplayName
    if (-not ($dn -match 'GameLoop|Tencent|Androws|MobileGamePC' -or
              [string]$e.InstallLocation -match 'GameLoop' -or
              [string]$e.DisplayIcon -match 'GameLoop')) { continue }
    foreach ($c in @($e.InstallLocation, $e.DisplayIcon, $e.UninstallString)) {
        if (-not $c) { continue }
        $c2 = ($c -replace '^"([^"]+)".*', '$1')
        try { Add-Root ([IO.Path]::GetDirectoryName($c2)) } catch { }
    }
}

# 5) GameLoop shortcuts (desktop + start menu, all users)
try {
    $wsh = New-Object -ComObject WScript.Shell
    foreach ($ld in @("$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop",
                      "$env:APPDATA\Microsoft\Windows\Start Menu",
                      "$env:ProgramData\Microsoft\Windows\Start Menu")) {
        if (-not (Test-Path -LiteralPath $ld)) { continue }
        foreach ($lnk in @(Get-ChildItem -LiteralPath $ld -Recurse -Force -Filter '*.lnk' -File -ErrorAction SilentlyContinue)) {
            $t = ''
            try { $t = [string]$wsh.CreateShortcut($lnk.FullName).TargetPath } catch { }
            if ($t -match '(?i)gameloop|tencent|androws') {
                try { Add-Root ([IO.Path]::GetDirectoryName($t)) } catch { }
                foreach ($u in (Get-UpDirs $t 3)) { Add-Root $u }
            }
        }
    }
} catch { }

# 6) common data folders sitting on every drive root
foreach ($d in (Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue | Where-Object { $_.Root })) {
    foreach ($sub in @('GameLoop', 'GameLoopData', 'Tencent\GameLoop', 'Games\Tencent\GameLoop',
                       'Program Files\Tencent\GameLoop', 'Program Files (x86)\Tencent\GameLoop',
                       'Games\GameLoop', 'Soft\GameLoop')) {
        Add-Root (Join-Path $d.Root $sub)
    }
}

# 7) a running GameLoop process tells us its own folder
foreach ($p in @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '(?i)GameLoop' })) {
    try { $t = $p.Path; if ($t) { Add-Root ([IO.Path]::GetDirectoryName($t)) } } catch { }
}

# ---- find sqlite3.dll (the engine we use instead of Python) ----
function Find-Sqlite([string]$root) {
    $out = @()
    if ([string]::IsNullOrWhiteSpace($root)) { return $out }
    try { $root = [IO.Path]::GetFullPath($root.Trim().Trim('"')).TrimEnd('\') } catch { return $out }
    if (-not (Test-Path -LiteralPath $root)) { return $out }
    foreach ($base in @($root, (Join-Path $root 'Application'), (Join-Path $root 'Tencent\GameLoop'))) {
        if (-not (Test-Path -LiteralPath $base)) { continue }
        $direct = Join-Path $base 'sqlite3.dll'
        if (Test-Path -LiteralPath $direct) { $out += $direct }
        foreach ($d in (Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue)) {
            $p = Join-Path $d.FullName 'sqlite3.dll'
            if (Test-Path -LiteralPath $p) { $out += $p }
        }
    }
    if (-not $out) {
        try {
            foreach ($h in (Get-ChildItem -LiteralPath $root -Recurse -Depth 5 -Filter 'sqlite3.dll' -File -ErrorAction SilentlyContinue | Select-Object -First 3)) {
                $out += $h.FullName
            }
        } catch { }
    }
    return $out
}

# ---- find Configs.db (the settings database) ----
function Find-Db([string]$root) {
    $out = @()
    if ([string]::IsNullOrWhiteSpace($root)) { return $out }
    try { $root = [IO.Path]::GetFullPath($root.Trim().Trim('"')).TrimEnd('\') } catch { return $out }
    if (-not (Test-Path -LiteralPath $root)) { return $out }
    foreach ($base in @($root, (Join-Path $root 'db'), (Join-Path $root 'GameLoop'),
                        (Join-Path $root 'Tencent\GameLoop'), (Join-Path $root 'Data'),
                        (Join-Path $root 'UserData'))) {
        $p = Join-Path $base 'Configs.db'
        if (Test-Path -LiteralPath $p) { $out += $p }
        $p2 = Join-Path $base 'db\Configs.db'
        if (Test-Path -LiteralPath $p2) { $out += $p2 }
    }
    if (-not $out) {
        try {
            foreach ($h in (Get-ChildItem -LiteralPath $root -Recurse -Depth 6 -Filter 'Configs.db' -File -ErrorAction SilentlyContinue | Select-Object -First 3)) {
                if ($h.FullName -match '(?i)[\\/]db[\\/]Configs\.db$' -or $h.DirectoryName -match '(?i)GameLoop') { $out += $h.FullName }
            }
        } catch { }
    }
    return $out
}

# ---- search every root we collected ----
$dllCands = @()
$dbCands = @()
foreach ($r in $script:roots) {
    foreach ($hit in (Find-Sqlite $r)) { $dllCands += $hit }
    foreach ($hit in (Find-Db $r)) { $dbCands += $hit }
}
$dllCands = @($dllCands | Sort-Object -Unique)
$dbCands  = @($dbCands  | Sort-Object -Unique)

# ---- last resort: ask the player to point at the GameLoop folder ----
if (-not $dllCands -or -not $dbCands) {
    Say ''
    Say 'Some GameLoop files were not found automatically.'
    Say 'Right-click the GameLoop shortcut, choose "Open file location",'
    Say 'then copy that folder path and paste it below.'
    $inp = ''
    try { $inp = (Read-Host '  Paste the GameLoop folder here').Trim().Trim('"') } catch { }
    if ($inp) {
        foreach ($hit in (Find-Sqlite $inp)) { $dllCands += $hit }
        foreach ($hit in (Find-Db $inp)) { $dbCands += $hit }
        foreach ($u in (Get-UpDirs $inp 4)) {
            foreach ($hit in (Find-Sqlite $u)) { $dllCands += $hit }
            foreach ($hit in (Find-Db $u)) { $dbCands += $hit }
        }
        $dllCands = @($dllCands | Sort-Object -Unique)
        $dbCands  = @($dbCands  | Sort-Object -Unique)
    }
}

if (-not $dllCands) {
    Write-Host "ERROR: sqlite3.dll was not found inside the GameLoop folder." -ForegroundColor Red
    Say "Check that GameLoop is really installed on this PC."
    Say "If antivirus removed GameLoop's file 'sqlite3.dll', restore it"
    Say "(it is a normal GameLoop file) or reinstall GameLoop, then run this file again."
    exit 1
}
if (-not $dbCands) {
    Write-Host "ERROR: Configs.db was not found." -ForegroundColor Red
    Say "Install GameLoop, run it once (so it creates its settings),"
    Say "close it, then run this file again."
    exit 1
}

$dll = ($dllCands | ForEach-Object { Get-Item -LiteralPath $_ } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dbPath = ($dbCands | ForEach-Object { Get-Item -LiteralPath $_ } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName

Say ("Engine : " + $dll)
Say ("Database: " + $dbPath)

# ---- close GameLoop so the settings can be saved ----
function Get-GL {
    @(Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.ProcessName -match '^(GameLoop|AndroidEmulator|GLABox|aow)' })
}
$running = Get-GL
if ($running) {
    Say "Closing GameLoop so the settings can be saved..."
    # method 1: PowerShell
    $running | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    # method 2: taskkill (sometimes works when Stop-Process does not)
    if (Get-GL) {
        foreach ($n in @('GameLoop.exe','GameLoopAssistant.exe','GameLoopEmulator.exe',
                         'GameLoopVfs.exe','GameLoopVm.exe','GameLoopService.exe',
                         'GameLoopDldSvr.exe','GLABoxHeadless.exe','aow_exe.exe')) {
            & taskkill /F /IM $n 2>$null | Out-Null
        }
        Start-Sleep -Seconds 3
    }
    $left = Get-GL
    if ($left) {
        Write-Host "ERROR: GameLoop is still running and could not be closed." -ForegroundColor Red
        Say ("Still running: " + (($left | ForEach-Object { $_.ProcessName }) -join ', '))
        Say ""
        Say "Fix - do ONE of these:"
        Say "  A) Right-click the GameLoop icon in the tray (bottom right)"
        Say "     -> Quit, then run this file again."
        Say "  B) Right-click THIS file -> Run as administrator, then run it again."
        exit 1
    }
    Say "GameLoop closed."
}

# ---- C# bridge to sqlite3.dll (UTF-8 safe) ----
$cs = @"
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class SQ {
    static IntPtr db = IntPtr.Zero;
    const string D = @"$dll";

    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_open_v2")]
    static extern int sqlite3_open_v2(byte[] fn, out IntPtr pdb, int flags, IntPtr vfs);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_exec")]
    static extern int sqlite3_exec(IntPtr pdb, byte[] sql, IntPtr cb, IntPtr arg, IntPtr err);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_prepare_v2")]
    static extern int sqlite3_prepare_v2(IntPtr pdb, byte[] sql, int nbyte, out IntPtr stmt, out IntPtr tail);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_step")]
    static extern int sqlite3_step(IntPtr stmt);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_column_count")]
    static extern int sqlite3_column_count(IntPtr stmt);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_column_text")]
    static extern IntPtr sqlite3_column_text(IntPtr stmt, int i);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_finalize")]
    static extern int sqlite3_finalize(IntPtr stmt);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_changes")]
    static extern int sqlite3_changes(IntPtr pdb);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_errmsg")]
    static extern IntPtr sqlite3_errmsg(IntPtr pdb);
    [DllImport(D, CallingConvention = CallingConvention.Cdecl, EntryPoint = "sqlite3_close")]
    static extern int sqlite3_close(IntPtr pdb);

    static byte[] B(string s) { return Encoding.UTF8.GetBytes(s + "\0"); }

    static string S(IntPtr p) {
        if (p == IntPtr.Zero) return null;
        int n = 0;
        while (Marshal.ReadByte(p, n) != 0) n++;
        byte[] b = new byte[n];
        Marshal.Copy(p, b, 0, n);
        return Encoding.UTF8.GetString(b);
    }

    public static int Open(string path) {
        Close();
        IntPtr h;
        int rc = sqlite3_open_v2(B(path), out h, 6, IntPtr.Zero);
        db = h;
        return rc;
    }
    public static string Err() {
        if (db == IntPtr.Zero) return "no db handle";
        return S(sqlite3_errmsg(db));
    }
    public static int Exec(string sql) {
        return sqlite3_exec(db, B(sql), IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
    }
    public static int Changes() { return sqlite3_changes(db); }
    public static string[] QueryOne(string sql) {
        IntPtr st, tail;
        int rc = sqlite3_prepare_v2(db, B(sql), -1, out st, out tail);
        if (rc != 0) return null;
        string[] row = null;
        if (sqlite3_step(st) == 100) {
            int n = sqlite3_column_count(st);
            row = new string[n];
            for (int i = 0; i < n; i++) row[i] = S(sqlite3_column_text(st, i));
        }
        sqlite3_finalize(st);
        return row;
    }
    public static void Close() {
        if (db != IntPtr.Zero) { sqlite3_close(db); db = IntPtr.Zero; }
    }
}
"@
try {
    Add-Type -TypeDefinition $cs -ErrorAction Stop
} catch {
    Write-Host ("ERROR: bridge compile failed: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
}

# ---- backup ----
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$bak = $dbPath + '.bak_' + $stamp
Copy-Item -LiteralPath $dbPath -Destination $bak -Force
foreach ($sfx in @('-wal', '-shm')) {
    $src = $dbPath + $sfx
    if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination ($bak + $sfx) -Force }
}
Say ("Backup: " + $bak)

# ---- open with retry ----
$rc = 1
for ($t = 0; $t -lt 12 -and $rc -ne 0; $t++) {
    $rc = [SQ]::Open($dbPath)
    if ($rc -ne 0) { Start-Sleep -Milliseconds 500 }
}
if ($rc -ne 0) {
    Write-Host ("ERROR: cannot open Configs.db (code " + $rc + ": " + [SQ]::Err() + ")") -ForegroundColor Red
    Say "Close GameLoop from the system tray and run this file again."
    [SQ]::Close()
    exit 1
}

# ---- did we find PUBG (com.tencent.ig) in that database? ----
$hasGame = $false
try {
    $g = [SQ]::QueryOne("SELECT COUNT(*) FROM configs WHERE key LIKE '%com.tencent.ig%'")
    if ($g -and $g[0] -and [int]$g[0] -gt 0) { $hasGame = $true }
} catch { }
if ($hasGame) {
    Say "Game   : PUBG Mobile (com.tencent.ig) FOUND in this database"
} else {
    Say "Game   : PUBG Mobile was NOT seen in this database yet."
    Say "         Open GameLoop + PUBG once, close everything, run this again."
}

function Get-Obj($key) {
    $r = [SQ]::QueryOne(("SELECT value, json_data FROM configs WHERE key='" + $key + "'"))
    if (-not $r) { return $null }
    $s = $r[0]
    if ([string]::IsNullOrEmpty($s)) { $s = $r[1] }
    if ([string]::IsNullOrEmpty($s)) { return $null }
    try { return ($s | ConvertFrom-Json) } catch { return $null }
}
function Set-Prop($o, $n, $v) {
    if ($o.PSObject.Properties.Name -contains $n) { $o.$n = $v }
    else { $o | Add-Member -NotePropertyName $n -NotePropertyValue $v }
}
function Put-Obj($key, $o) {
    $j = $o | ConvertTo-Json -Compress -Depth 32
    $e = $j.Replace("'", "''")
    $sql = "UPDATE configs SET value='" + $e + "', json_data='" + $e + "' WHERE key='" + $key + "'"
    $rc = [SQ]::Exec($sql)
    if ($rc -ne 0) { Write-Host ("  ERROR update " + $key + ": " + [SQ]::Err()) -ForegroundColor Red; return }
    if ([SQ]::Changes() -eq 0) {
        $sql = "INSERT INTO configs(key, value, json_data) VALUES('" + $key + "','" + $e + "','" + $e + "')"
        $rc = [SQ]::Exec($sql)
        if ($rc -ne 0) { Write-Host ("  ERROR insert " + $key + ": " + [SQ]::Err()) -ForegroundColor Red; return }
    }
    Say ("set " + $key)
}

try {
    # ---- drop old guard triggers, we re-create them at the end ----
    $guards = @('guard_host_ins', 'guard_host_upd', 'guard_local_ins', 'guard_local_upd',
                'protect_settings_com_tencent_ig_guest_ins_fix',
                'protect_settings_com_tencent_ig_guest_upd')
    foreach ($g in $guards) {
        $rc = [SQ]::Exec(('DROP TRIGGER IF EXISTS "' + $g + '"'))
        if ($rc -ne 0) { Say ("note: trigger " + $g + " -> " + [SQ]::Err()) }
    }
    Say "old guard triggers removed"

    # ---- 120 FPS ceiling (system / launcher / camera) ----
    foreach ($k in @('androws.com.tencent.androws.host_config',
                     'androws.com.tencent.launcher.host_config',
                     'androws.com.android.camera2.host_config')) {
        $o = Get-Obj $k
        if (-not $o) { $o = New-Object PSObject }
        Set-Prop $o 'default_frame_rate' 120
        Set-Prop $o 'maximum_frame_rate' 300
        Put-Obj $k $o
    }

    # ---- game: resolution / quality / latency ----
    $k = 'androws.com.tencent.ig.local_user_config'
    $o = Get-Obj $k
    if (-not $o) { $o = New-Object PSObject }
    Set-Prop $o 'frame_rate' 120
    Set-Prop $o 'clarity' 3
    Set-Prop $o 'aspect_ratio' 0
    Set-Prop $o 'graphics_quality' 1
    Set-Prop $o 'is_use_automatic_resolution' 0
    Set-Prop $o 'default_frame_gen_on' $false
    Set-Prop $o 'low_latency_mode' $true
    Set-Prop $o 'vertical_sync' $false
    Set-Prop $o 'texture_compression' $true
    Set-Prop $o 'user_select_clarity' $true
    Set-Prop $o 'user_select_aspect_ratio' $true
    Put-Obj $k $o

    # ---- game: engine side (auto-res OFF, frame gen OFF, dpi 320) ----
    $k = 'androws.com.tencent.ig.host_config'
    $o = Get-Obj $k
    if (-not $o) { $o = New-Object PSObject }
    Set-Prop $o 'default_frame_rate' 120
    Set-Prop $o 'maximum_frame_rate' 120
    Set-Prop $o 'is_use_automatic_resolution' 0
    Set-Prop $o 'graphics_quality' 1
    Set-Prop $o 'force_desktop_mode' $true
    Set-Prop $o 'disable_frame_generation' $true
    Set-Prop $o 'dpi' 320
    Put-Obj $k $o

    # ---- texture compression ----
    $k = 'androws.com.tencent.androws.guest_config'
    $o = Get-Obj $k
    if (-not $o) { $o = New-Object PSObject }
    Set-Prop $o 'enable_texturecompression' $true
    Put-Obj $k $o

    # ---- device identity (120Hz tablet) ----
    $k = 'androws.com.tencent.ig.guest_config'
    $o = Get-Obj $k
    if (-not $o) { $o = New-Object PSObject }
    Set-Prop $o 'javaReflects' @(
        'android.os.Build:MODEL:SM-X930',
        'android.os.Build:PRODUCT:gts11uwifi',
        'android.os.Build:BRAND:samsung',
        'android.os.Build:MANUFACTURER:samsung')
    Put-Obj $k $o

    # ---- re-create the guard triggers so GameLoop cannot undo this ----
    $trig = @()
    $trig += @'
CREATE TRIGGER IF NOT EXISTS guard_host_ins AFTER INSERT ON configs FOR EACH ROW WHEN NEW.key='androws.com.tencent.ig.host_config' AND json_valid(COALESCE(NULLIF(NEW.value,''),'{}')) AND (COALESCE(NEW.value,'')<>(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.is_use_automatic_resolution',0,'$.graphics_quality',1,'$.default_frame_rate',120,'$.maximum_frame_rate',120,'$.force_desktop_mode',json('true'),'$.disable_frame_generation',json('true'),'$.dpi',320)) OR COALESCE(NEW.json_data,'')<>COALESCE(NEW.value,'')) BEGIN UPDATE configs SET value=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.is_use_automatic_resolution',0,'$.graphics_quality',1,'$.default_frame_rate',120,'$.maximum_frame_rate',120,'$.force_desktop_mode',json('true'),'$.disable_frame_generation',json('true'),'$.dpi',320)), json_data=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.is_use_automatic_resolution',0,'$.graphics_quality',1,'$.default_frame_rate',120,'$.maximum_frame_rate',120,'$.force_desktop_mode',json('true'),'$.disable_frame_generation',json('true'),'$.dpi',320)) WHERE key='androws.com.tencent.ig.host_config'; END
'@
    $trig += @'
CREATE TRIGGER IF NOT EXISTS guard_host_upd AFTER UPDATE ON configs FOR EACH ROW WHEN NEW.key='androws.com.tencent.ig.host_config' AND json_valid(COALESCE(NULLIF(NEW.value,''),'{}')) AND (COALESCE(NEW.value,'')<>(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.is_use_automatic_resolution',0,'$.graphics_quality',1,'$.default_frame_rate',120,'$.maximum_frame_rate',120,'$.force_desktop_mode',json('true'),'$.disable_frame_generation',json('true'),'$.dpi',320)) OR COALESCE(NEW.json_data,'')<>COALESCE(NEW.value,'')) BEGIN UPDATE configs SET value=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.is_use_automatic_resolution',0,'$.graphics_quality',1,'$.default_frame_rate',120,'$.maximum_frame_rate',120,'$.force_desktop_mode',json('true'),'$.disable_frame_generation',json('true'),'$.dpi',320)), json_data=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.is_use_automatic_resolution',0,'$.graphics_quality',1,'$.default_frame_rate',120,'$.maximum_frame_rate',120,'$.force_desktop_mode',json('true'),'$.disable_frame_generation',json('true'),'$.dpi',320)) WHERE key='androws.com.tencent.ig.host_config'; END
'@
    $trig += @'
CREATE TRIGGER IF NOT EXISTS guard_local_ins AFTER INSERT ON configs FOR EACH ROW WHEN NEW.key='androws.com.tencent.ig.local_user_config' AND json_valid(COALESCE(NULLIF(NEW.value,''),'{}')) AND (COALESCE(NEW.value,'')<>(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.clarity',3,'$.user_select_clarity',json('true'),'$.graphics_quality',1,'$.is_use_automatic_resolution',0,'$.aspect_ratio',0,'$.default_frame_gen_on',json('false'),'$.frame_rate',120,'$.low_latency_mode',json('true'),'$.vertical_sync',json('false'),'$.texture_compression',json('true'))) OR COALESCE(NEW.json_data,'')<>COALESCE(NEW.value,'')) BEGIN UPDATE configs SET value=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.clarity',3,'$.user_select_clarity',json('true'),'$.graphics_quality',1,'$.is_use_automatic_resolution',0,'$.aspect_ratio',0,'$.default_frame_gen_on',json('false'),'$.frame_rate',120,'$.low_latency_mode',json('true'),'$.vertical_sync',json('false'),'$.texture_compression',json('true'))), json_data=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.clarity',3,'$.user_select_clarity',json('true'),'$.graphics_quality',1,'$.is_use_automatic_resolution',0,'$.aspect_ratio',0,'$.default_frame_gen_on',json('false'),'$.frame_rate',120,'$.low_latency_mode',json('true'),'$.vertical_sync',json('false'),'$.texture_compression',json('true'))) WHERE key='androws.com.tencent.ig.local_user_config'; END
'@
    $trig += @'
CREATE TRIGGER IF NOT EXISTS guard_local_upd AFTER UPDATE ON configs FOR EACH ROW WHEN NEW.key='androws.com.tencent.ig.local_user_config' AND json_valid(COALESCE(NULLIF(NEW.value,''),'{}')) AND (COALESCE(NEW.value,'')<>(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.clarity',3,'$.user_select_clarity',json('true'),'$.graphics_quality',1,'$.is_use_automatic_resolution',0,'$.aspect_ratio',0,'$.default_frame_gen_on',json('false'),'$.frame_rate',120,'$.low_latency_mode',json('true'),'$.vertical_sync',json('false'),'$.texture_compression',json('true'))) OR COALESCE(NEW.json_data,'')<>COALESCE(NEW.value,'')) BEGIN UPDATE configs SET value=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.clarity',3,'$.user_select_clarity',json('true'),'$.graphics_quality',1,'$.is_use_automatic_resolution',0,'$.aspect_ratio',0,'$.default_frame_gen_on',json('false'),'$.frame_rate',120,'$.low_latency_mode',json('true'),'$.vertical_sync',json('false'),'$.texture_compression',json('true'))), json_data=(json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.clarity',3,'$.user_select_clarity',json('true'),'$.graphics_quality',1,'$.is_use_automatic_resolution',0,'$.aspect_ratio',0,'$.default_frame_gen_on',json('false'),'$.frame_rate',120,'$.low_latency_mode',json('true'),'$.vertical_sync',json('false'),'$.texture_compression',json('true'))) WHERE key='androws.com.tencent.ig.local_user_config'; END
'@
    $trig += @'
CREATE TRIGGER IF NOT EXISTS protect_settings_com_tencent_ig_guest_ins_fix AFTER INSERT ON configs FOR EACH ROW WHEN NEW.key='androws.com.tencent.ig.guest_config' AND json_valid(COALESCE(NULLIF(NEW.value,''),'{}')) AND (COALESCE(json_extract(NEW.value,'$.javaReflects'),'')<>'["android.os.Build:MODEL:SM-X930","android.os.Build:PRODUCT:gts11uwifi","android.os.Build:BRAND:samsung","android.os.Build:MANUFACTURER:samsung"]' OR COALESCE(NEW.json_data,'')<>COALESCE(NEW.value,'')) BEGIN UPDATE configs SET value=json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.javaReflects',json('["android.os.Build:MODEL:SM-X930","android.os.Build:PRODUCT:gts11uwifi","android.os.Build:BRAND:samsung","android.os.Build:MANUFACTURER:samsung"]')), json_data=json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.javaReflects',json('["android.os.Build:MODEL:SM-X930","android.os.Build:PRODUCT:gts11uwifi","android.os.Build:BRAND:samsung","android.os.Build:MANUFACTURER:samsung"]')) WHERE key='androws.com.tencent.ig.guest_config'; END
'@
    $trig += @'
CREATE TRIGGER IF NOT EXISTS protect_settings_com_tencent_ig_guest_upd AFTER UPDATE ON configs FOR EACH ROW WHEN NEW.key='androws.com.tencent.ig.guest_config' AND json_valid(COALESCE(NULLIF(NEW.value,''),'{}')) AND (COALESCE(json_extract(NEW.value,'$.javaReflects'),'')<>'["android.os.Build:MODEL:SM-X930","android.os.Build:PRODUCT:gts11uwifi","android.os.Build:BRAND:samsung","android.os.Build:MANUFACTURER:samsung"]' OR COALESCE(NEW.json_data,'')<>COALESCE(NEW.value,'')) BEGIN UPDATE configs SET value=json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.javaReflects',json('["android.os.Build:MODEL:SM-X930","android.os.Build:PRODUCT:gts11uwifi","android.os.Build:BRAND:samsung","android.os.Build:MANUFACTURER:samsung"]')), json_data=json_set(COALESCE(NULLIF(NEW.value,''),'{}'),'$.javaReflects',json('["android.os.Build:MODEL:SM-X930","android.os.Build:PRODUCT:gts11uwifi","android.os.Build:BRAND:samsung","android.os.Build:MANUFACTURER:samsung"]')) WHERE key='androws.com.tencent.ig.guest_config'; END
'@
    foreach ($t in $trig) {
        $rc = [SQ]::Exec($t)
        if ($rc -ne 0) { Write-Host ("  ERROR trigger: " + [SQ]::Err()) -ForegroundColor Red }
    }
    Say "guard triggers installed (GameLoop cannot undo the setup)"

    # ---- registry: FPS counter + fullscreen compat ----
    $rk = 'HKCU:\Software\Tencent\GameLoop\GameLoop'
    if (-not (Test-Path $rk)) { New-Item -Path $rk -Force | Out-Null }
    New-ItemProperty -Path $rk -Name 'ShowFps' -Value 1 -PropertyType DWord -Force | Out-Null
    Say "set ShowFps = 1"

    $layer = 'HKCU:\Software\Microsoft\Windows\NT\CurrentVersion\AppCompatFlags\Layers'
    if (-not (Test-Path $layer)) { New-Item -Path $layer -Force | Out-Null }
    $exes = @()
    foreach ($base in @((Join-Path $env:ProgramFiles 'Tencent\GameLoop\Application'),
                        (Join-Path ${env:ProgramFiles(x86)} 'Tencent\GameLoop\Application'))) {
        if ($base -and (Test-Path -LiteralPath $base)) {
            foreach ($d in (Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue)) {
                $exes += (Join-Path $d.FullName 'GameLoopEmulator.exe')
                $exes += (Join-Path $d.FullName 'GameLoopBox\GLABoxHeadless.exe')
            }
        }
    }
    $exes += 'C:\Program Files\TxGameAssistant\UI\AndroidEmulatorEn.exe'
    foreach ($e in $exes) {
        if (Test-Path -LiteralPath $e) {
            New-ItemProperty -Path $layer -Name $e -Value '~ DISABLEDXMAXIMIZEDWINDOWEDMODE' -PropertyType String -Force | Out-Null
            Say ("set compat: " + (Split-Path $e -Leaf))
        }
    }

    # ---- verify ----
    Write-Host ""
    Write-Host "  ---- RESULT ----" -ForegroundColor Cyan
    $checks = @(
        @('androws.com.tencent.ig.local_user_config', 'frame_rate', 120),
        @('androws.com.tencent.ig.local_user_config', 'clarity', 3),
        @('androws.com.tencent.ig.local_user_config', 'graphics_quality', 1),
        @('androws.com.tencent.ig.local_user_config', 'is_use_automatic_resolution', 0),
        @('androws.com.tencent.ig.host_config', 'maximum_frame_rate', 120),
        @('androws.com.tencent.ig.host_config', 'is_use_automatic_resolution', 0),
        @('androws.com.tencent.ig.host_config', 'dpi', 320),
        @('androws.com.tencent.ig.host_config', 'disable_frame_generation', $true),
        @('androws.com.tencent.androws.host_config', 'maximum_frame_rate', 300),
        @('androws.com.tencent.launcher.host_config', 'maximum_frame_rate', 300),
        @('androws.com.android.camera2.host_config', 'maximum_frame_rate', 300)
    )
    $bad = 0
    foreach ($c in $checks) {
        $o = Get-Obj $c[0]
        $got = $null
        if ($o) { $got = $o.($c[1]) }
        $ok = ($got -ne $null -and "$got" -eq "$($c[2])")
        if ($ok) { Write-Host ("  [OK]      " + $c[1] + " = " + $got) -ForegroundColor Green }
        else { Write-Host ("  [CHANGED] " + $c[1] + " = " + $got + "  (want " + $c[2] + ")") -ForegroundColor Yellow; $bad++ }
    }
    $o = Get-Obj 'androws.com.tencent.ig.guest_config'
    if ($o -and $o.javaReflects -and ("" + $o.javaReflects) -match 'SM-X930') {
        Write-Host "  [OK]      javaReflects = SM-X930" -ForegroundColor Green
    } else {
        Write-Host "  [CHANGED] javaReflects = missing" -ForegroundColor Yellow; $bad++
    }
    $tg = [SQ]::QueryOne("SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name IN ('guard_host_ins','guard_host_upd','guard_local_ins','guard_local_upd','protect_settings_com_tencent_ig_guest_ins_fix','protect_settings_com_tencent_ig_guest_upd')")
    if ($tg -and $tg[0] -eq '6') {
        Write-Host "  [OK]      guard triggers = 6" -ForegroundColor Green
    } else {
        Write-Host "  [CHANGED] guard triggers = $($tg[0])  (want 6)" -ForegroundColor Yellow; $bad++
    }

    Write-Host ""
    if ($bad -eq 0) {
        Write-Host "  RESULT: ALL GOOD - the setup is applied." -ForegroundColor Green
    } else {
        Write-Host ("  RESULT: " + $bad + " item(s) changed - run this file again.") -ForegroundColor Yellow
    }
} finally {
    [SQ]::Close()
}
exit 0
