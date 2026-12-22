<#
  Doro 智能安全桌宠 · 一键卸载器 v2.0
  ------------------------------------------------------------------
  本脚本永远从 %TEMP%\DoroPetUninstall_xxx\ 里运行（先复制出来），
  所以它能安全地把整个安装目录连同自己所在的原始副本一起删掉。

  所有参数走「环境变量」而不是命令行：中文路径 / 空格 / & 等特殊字符
  都不会因为 cmd 代码页或引号解析被破坏。

    DORO_APP_DIR          必填：发布包根目录（含 .doro_pkg 与 DoroPet.exe）
    DORO_CONFIRMED        1 = 程序内已确认，跳过确认窗体
    DORO_REMOVE_USER      1 = 连个人数据（配置 / API Key / Live2D 模型）一起删
    DORO_REMOVE_EXT       1 = 删除浏览器插件副本
    DORO_REMOVE_LNK       1 = 删除桌面 / 开始菜单 / 启动里的 Doro 快捷方式
    DORO_OPEN_EXTENSIONS  1 = 完成后打开 edge://extensions 供手动移除扩展
    DORO_WAIT_PID         主程序 PID，先等它自己退出
    DORO_LOG              日志路径（默认写在脚本同目录）

  演练 / 自动化用（普通用户不会设置）：
    DORO_SANDBOX          1 = 不弹完成框、不自删临时目录
    DORO_SKIP_KILL        1 = 不结束任何进程
    DORO_SKIP_REGISTRY    1 = 不动注册表
    DORO_USER_DIR         覆盖 %APPDATA%\DoroPet
    DORO_LOCAL_DIR        覆盖 %LOCALAPPDATA%\DoroPet
    DORO_DESKTOP_DIRS     分号分隔，覆盖快捷方式搜索目录
#>

$ErrorActionPreference = 'Continue'
$script:failures = New-Object System.Collections.ArrayList
$root = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path $MyInvocation.MyCommand.Path -Parent }
$logPath = if ($env:DORO_LOG) { $env:DORO_LOG } else { Join-Path $root 'uninstall.log' }

function Write-Log([string]$msg) {
    $line = ('[{0}] {1}' -f (Get-Date -Format 'HH:mm:ss'), $msg)
    try { Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8 -ErrorAction Stop } catch { }
    Write-Verbose $line
}

function Get-Opt([string]$name, [string]$default) {
    $v = [Environment]::GetEnvironmentVariable($name)
    if ([string]::IsNullOrEmpty($v)) { return $default }
    return $v
}

function Test-Yes([string]$v) { return ($v -eq '1' -or $v -eq 'true' -or $v -eq 'True') }

# ---------------------------------------------------------------- 路径计算
$AppDir = $env:DORO_APP_DIR
if ([string]::IsNullOrWhiteSpace($AppDir)) {
    # 直接双击 ps1 的兜底：以脚本所在目录的上两级作为安装目录
    $AppDir = (Resolve-Path (Join-Path $root '..\..') -ErrorAction SilentlyContinue).Path
}
$AppDir = [IO.Path]::GetFullPath($AppDir.TrimEnd('\'))

$UserDir = if ($env:DORO_USER_DIR) { $env:DORO_USER_DIR } `
           else { Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'DoroPet' }
$LocalDir = if ($env:DORO_LOCAL_DIR) { $env:DORO_LOCAL_DIR } `
            else { Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'DoroPet' }
$ExtDir = Join-Path $LocalDir 'WebRiskGuard'

$removeUser = Test-Yes (Get-Opt 'DORO_REMOVE_USER' '0')
$removeExt  = Test-Yes (Get-Opt 'DORO_REMOVE_EXT'  '1')
$removeLnk  = Test-Yes (Get-Opt 'DORO_REMOVE_LNK'  '1')
$openExt    = Test-Yes (Get-Opt 'DORO_OPEN_EXTENSIONS' '0')
$confirmed  = Test-Yes (Get-Opt 'DORO_CONFIRMED' '0')
$sandbox    = Test-Yes (Get-Opt 'DORO_SANDBOX' '0')

function Get-PlanText($optExt, $optLnk, $optUser) {
    if ($null -eq $optExt)  { $optExt = $removeExt }
    if ($null -eq $optLnk)  { $optLnk = $removeLnk }
    if ($null -eq $optUser) { $optUser = $removeUser }
    $lines = New-Object System.Collections.ArrayList
    [void]$lines.Add('即将清理以下项目：')
    [void]$lines.Add('')
    [void]$lines.Add('  [必删] 程序目录')
    [void]$lines.Add(('           {0}' -f $AppDir))
    [void]$lines.Add('  [必删] 开机自启动项 / 正在运行的 DoroPet、DoroWhisper 进程')
    if ($optExt)  { [void]$lines.Add('  [删除] 浏览器插件副本') }
    else          { [void]$lines.Add('  [保留] 浏览器插件副本') }
    [void]$lines.Add(('           {0}' -f $ExtDir))
    if ($optLnk)  { [void]$lines.Add('  [删除] 桌面 / 开始菜单 / 启动里的 Doro 快捷方式') }
    else          { [void]$lines.Add('  [保留] 桌面 / 开始菜单 / 启动里的 Doro 快捷方式') }
    if ($optUser) { [void]$lines.Add('  [删除] 个人数据：设置 / API Key / Live2D 模型') }
    else          { [void]$lines.Add('  [保留] 个人数据：设置 / API Key / Live2D 模型') }
    [void]$lines.Add(('           {0}' -f $UserDir))
    [void]$lines.Add('')
    [void]$lines.Add('注意：浏览器里「已加载的扩展」受浏览器安全限制，')
    [void]$lines.Add('      任何程序都不能替你删除，请到 edge://extensions 手动移除。')
    return ($lines -join "`r`n")
}

# ---------------------------------------------------------------- 确认窗体
function Show-ConfirmDialog {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $font = New-Object System.Drawing.Font('Microsoft YaHei', 10)
    $bold = New-Object System.Drawing.Font('Microsoft YaHei', 13, [System.Drawing.FontStyle]::Bold)

    $form = New-Object System.Windows.Forms.Form
    $form.Text = '卸载 Doro 智能安全桌宠'
    $form.Size = New-Object System.Drawing.Size(690, 600)
    $form.StartPosition = 'CenterScreen'
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.TopMost = $true
    $form.ShowInTaskbar = $true
    $form.Font = $font
    $form.BackColor = [System.Drawing.Color]::FromArgb(255, 248, 251)

    $lbl = New-Object System.Windows.Forms.Label
    $lbl.Text = '一键卸载 · 请确认清理范围'
    $lbl.Font = $bold
    $lbl.ForeColor = [System.Drawing.Color]::FromArgb(192, 91, 135)
    $lbl.Location = New-Object System.Drawing.Point(22, 16)
    $lbl.Size = New-Object System.Drawing.Size(640, 30)
    $form.Controls.Add($lbl)

    $sub = New-Object System.Windows.Forms.Label
    $sub.Text = '卸载器会先结束桌宠进程，再清理下面的内容。个人数据默认保留，方便以后重装。'
    $sub.Location = New-Object System.Drawing.Point(22, 52)
    $sub.Size = New-Object System.Drawing.Size(640, 24)
    $sub.ForeColor = [System.Drawing.Color]::FromArgb(90, 96, 105)
    $form.Controls.Add($sub)

    $box = New-Object System.Windows.Forms.TextBox
    $box.Multiline = $true
    $box.ReadOnly = $true
    $box.ScrollBars = 'Vertical'
    $box.WordWrap = $true
    $box.BackColor = [System.Drawing.Color]::White
    $box.Location = New-Object System.Drawing.Point(22, 86)
    $box.Size = New-Object System.Drawing.Size(632, 196)
    $box.Text = Get-PlanText
    $box.TabStop = $false          # 别让只读清单抢焦点，否则一打开就是整片蓝色选中
    $form.Controls.Add($box)

    $cbLnk = New-Object System.Windows.Forms.CheckBox
    $cbLnk.Text = '删除桌面 / 开始菜单 / 启动里的 Doro 快捷方式'
    $cbLnk.Checked = $removeLnk
    $cbLnk.Location = New-Object System.Drawing.Point(26, 296)
    $cbLnk.Size = New-Object System.Drawing.Size(620, 28)
    $form.Controls.Add($cbLnk)

    $cbExt = New-Object System.Windows.Forms.CheckBox
    $cbExt.Text = '删除浏览器插件副本（WebRiskGuard）'
    $cbExt.Checked = $removeExt
    $cbExt.Location = New-Object System.Drawing.Point(26, 328)
    $cbExt.Size = New-Object System.Drawing.Size(620, 28)
    $form.Controls.Add($cbExt)

    $cbUser = New-Object System.Windows.Forms.CheckBox
    $cbUser.Text = '同时删除个人数据：设置、保存的 API Key、导入的 Live2D 模型（不可恢复）'
    $cbUser.Checked = $removeUser
    $cbUser.Location = New-Object System.Drawing.Point(26, 360)
    $cbUser.Size = New-Object System.Drawing.Size(620, 30)
    $cbUser.ForeColor = [System.Drawing.Color]::FromArgb(192, 57, 43)
    $form.Controls.Add($cbUser)

    $cbEdge = New-Object System.Windows.Forms.CheckBox
    $cbEdge.Text = '卸载完成后打开 Edge 扩展页，方便我手动移除扩展'
    $cbEdge.Checked = $false
    $cbEdge.Location = New-Object System.Drawing.Point(26, 396)
    $cbEdge.Size = New-Object System.Drawing.Size(620, 28)
    $form.Controls.Add($cbEdge)

    $warn = New-Object System.Windows.Forms.Label
    $warn.Text = '提示：浏览器扩展必须由你本人在 edge://extensions 点「移除」，Windows 不允许外部程序代删。'
    $warn.Location = New-Object System.Drawing.Point(22, 434)
    $warn.Size = New-Object System.Drawing.Size(640, 42)
    $warn.ForeColor = [System.Drawing.Color]::FromArgb(150, 90, 20)
    $form.Controls.Add($warn)

    $btnCancel = New-Object System.Windows.Forms.Button
    $btnCancel.Text = '取消'
    $btnCancel.Location = New-Object System.Drawing.Point(390, 502)
    $btnCancel.Size = New-Object System.Drawing.Size(120, 40)
    $btnCancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $form.Controls.Add($btnCancel)

    $btnOk = New-Object System.Windows.Forms.Button
    $btnOk.Text = '确认卸载'
    $btnOk.Location = New-Object System.Drawing.Point(522, 502)
    $btnOk.Size = New-Object System.Drawing.Size(132, 40)
    $btnOk.BackColor = [System.Drawing.Color]::FromArgb(192, 91, 135)
    $btnOk.ForeColor = [System.Drawing.Color]::White
    $btnOk.FlatStyle = 'Flat'
    $btnOk.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $form.Controls.Add($btnOk)

    # 勾选变化时实时刷新清单，避免「看到的」和「实际删的」不一致
    $refresh = { $box.Text = Get-PlanText $cbExt.Checked $cbLnk.Checked $cbUser.Checked }
    $cbLnk.Add_CheckedChanged($refresh)
    $cbExt.Add_CheckedChanged($refresh)
    $cbUser.Add_CheckedChanged($refresh)

    $form.AcceptButton = $btnOk
    $form.CancelButton = $btnCancel
    $form.Add_Shown({ $form.ActiveControl = $btnCancel; $form.Activate() })

    # 自动化演练用：4 秒后自动取消，便于无人工点击地验证窗体构建与显示
    if (Test-Yes (Get-Opt 'DORO_GUI_SELFTEST' '0')) {
        $autoTimer = New-Object System.Windows.Forms.Timer
        $autoTimer.Interval = 4000
        $autoTimer.Add_Tick({
            $autoTimer.Stop()
            $form.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
            $form.Close()
        })
        $autoTimer.Start()
    }

    $res = $form.ShowDialog()
    if ($res -ne [System.Windows.Forms.DialogResult]::OK) { return $false }
    $script:removeLnk = $cbLnk.Checked
    $script:removeExt = $cbExt.Checked
    $script:removeUser = $cbUser.Checked
    $script:openExt = $cbEdge.Checked
    $form.Dispose()
    return $true
}

# ---------------------------------------------------------------- 删除工具
function Remove-TreeSafe([string]$path, [string]$label) {
    if ([string]::IsNullOrWhiteSpace($path)) { return $true }
    if (-not (Test-Path -LiteralPath $path)) {
        Write-Log ("跳过（不存在）: {0}" -f $label)
        return $true
    }
    for ($i = 0; $i -lt 6; $i++) {
        try {
            Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
            Write-Log ("已删除: {0} -> {1}" -f $label, $path)
            return $true
        } catch {
            Start-Sleep -Milliseconds 700
        }
    }
    Write-Log ("删除失败: {0} -> {1}" -f $label, $path)
    [void]$script:failures.Add($label)
    return $false
}

function Stop-DoroProcesses {
    if (Test-Yes (Get-Opt 'DORO_SKIP_KILL' '0')) { Write-Log '演练模式：跳过进程清理'; return }
    $prefix = $AppDir.ToLowerInvariant()
    $list = @()
    try {
        $list = @(Get-CimInstance Win32_Process -ErrorAction Stop |
                  Where-Object { $_.Name -in @('DoroPet.exe', 'DoroWhisper.exe') })
    } catch {
        Write-Log ('枚举进程失败，改用 Get-Process: {0}' -f $_.Exception.Message)
        $list = @(Get-Process -Name 'DoroPet', 'DoroWhisper' -ErrorAction SilentlyContinue)
    }
    foreach ($p in $list) {
        $ep = ''
        try { if ($p.ExecutablePath) { $ep = $p.ExecutablePath.ToLowerInvariant() } } catch { }
        if (-not $ep) { try { if ($p.Path) { $ep = $p.Path.ToLowerInvariant() } } catch { } }
        # 只结束安装目录里的进程，绝不误杀同名的其它软件
        if ($ep -and $ep.StartsWith($prefix)) {
            $id = if ($p.ProcessId) { $p.ProcessId } else { $p.Id }
            try {
                Stop-Process -Id $id -Force -ErrorAction Stop
                Write-Log ("已结束进程: {0} (PID {1})" -f $p.Name, $id)
            } catch { Write-Log ("结束进程失败 PID {0}: {1}" -f $id, $_.Exception.Message) }
        } else {
            Write-Log ("跳过非本安装目录的进程: {0}" -f $p.Name)
        }
    }
}

function Remove-AutoStart {
    if (Test-Yes (Get-Opt 'DORO_SKIP_REGISTRY' '0')) { Write-Log '演练模式：跳过注册表'; return }
    try {
        $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey(
            'Software\Microsoft\Windows\CurrentVersion\Run', $true)
        if ($key) {
            if ($key.GetValueNames() -contains 'DoroPet') {
                $key.DeleteValue('DoroPet', $false)
                Write-Log '已删除开机自启项: HKCU\...\Run\DoroPet'
            } else { Write-Log '开机自启项本来就不存在' }
            $key.Close()
        }
    } catch { Write-Log ('清理开机自启失败: {0}' -f $_.Exception.Message) }
}

function Remove-DoroShortcuts {
    $dirs = @()
    if ($env:DORO_DESKTOP_DIRS) {
        $dirs = @($env:DORO_DESKTOP_DIRS -split ';' | Where-Object { $_.Trim() -ne '' })
    } else {
        try { $dirs += [Environment]::GetFolderPath('Desktop') } catch { }
        try { $dirs += [Environment]::GetFolderPath('CommonDesktopDirectory') } catch { }
        $sm = [Environment]::GetFolderPath('StartMenu')
        if ($sm) { $dirs += (Join-Path $sm 'Programs') }
        try { $dirs += [Environment]::GetFolderPath('Startup') } catch { }
    }
    foreach ($dir in ($dirs | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $dir)) { continue }
        $files = @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue)
        foreach ($f in $files) {
            if ($f.Extension -notin @('.lnk', '.bat', '.cmd')) { continue }
            if ($f.Name -notmatch 'Doro|doro|桌宠') { continue }
            # 内容二次校验：确实是 Doro 的启动器才删，避免误伤同名文件
            try {
                $bytes = [IO.File]::ReadAllBytes($f.FullName)
                $text = [Text.Encoding]::GetEncoding('ISO-8859-1').GetString($bytes) + ' ' +
                        [Text.Encoding]::Unicode.GetString($bytes)
            } catch { continue }
            if ($text -notmatch 'Doro|doro|桌宠') { continue }
            try {
                Remove-Item -LiteralPath $f.FullName -Force -ErrorAction Stop
                Write-Log ("已删除快捷方式: {0}" -f $f.FullName)
            } catch { Write-Log ("快捷方式删除失败: {0}" -f $f.FullName) }
        }
    }
}

function Remove-SelfTemp {
    if ($sandbox) { Write-Log '演练模式：保留临时目录与日志'; return }
    if ($script:failures.Count -gt 0) {
        Write-Log '存在失败项，保留临时目录以便排查'
        return
    }
    $tmp = $root.Replace("'", "''")
    $code = "Start-Sleep -Seconds 3; try { Remove-Item -LiteralPath '$tmp' -Recurse -Force -ErrorAction SilentlyContinue } catch {}"
    try {
        Start-Process -FilePath 'powershell.exe' `
            -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-Command', $code) `
            -WindowStyle Hidden | Out-Null
        Write-Log '已安排临时目录自清理'
    } catch { Write-Log '临时目录自清理安排失败（无害）' }
}

# ---------------------------------------------------------------- 主流程
Write-Log '==================== Doro 一键卸载开始 ===================='
Write-Log ("安装目录: {0}" -f $AppDir)
Write-Log ("脚本目录: {0}" -f $root)

# 安全阀门：只在确认是 Doro 发布包时才允许递归删除，防止误删任何别的目录
$marker = Join-Path $AppDir '.doro_pkg'
$mainExe = Join-Path $AppDir 'DoroPet.exe'
if (-not (Test-Path -LiteralPath $marker) -or -not (Test-Path -LiteralPath $mainExe)) {
    $msg = ('安全校验未通过，卸载已中止。' + "`r`n`r`n" +
            '目录里必须同时存在 .doro_pkg 标记文件和 DoroPet.exe：' + "`r`n" + $AppDir +
            "`r`n`r`n" + '没有删除任何文件。如果你确实想清理，请手动删除该文件夹。')
    Write-Log '安全校验失败：缺少 .doro_pkg 或 DoroPet.exe，已中止'
    if (-not $sandbox) {
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show($msg, 'Doro 卸载已中止', 'OK', 'Warning')
    }
    exit 2
}

# 确认窗体（程序内已经确认过就跳过）
if (-not $confirmed) {
    try {
        if (-not (Show-ConfirmDialog)) {
            Write-Log '用户取消卸载，未删除任何文件'
            Remove-SelfTemp
            exit 0
        }
    } catch {
        Write-Log ('确认窗体异常，按默认选项继续: {0}' -f $_.Exception.Message)
    }
}

Write-Log ("选项: 个人数据={0} 插件副本={1} 快捷方式={2} 打开扩展页={3}" -f `
           $removeUser, $removeExt, $removeLnk, $openExt)

# 1) 等主程序自己退出（程序内触发时会带 PID）
$waitPid = $env:DORO_WAIT_PID
if ($waitPid) {
    for ($i = 0; $i -lt 30; $i++) {
        $proc = Get-Process -Id $waitPid -ErrorAction SilentlyContinue
        if (-not $proc) { break }
        Start-Sleep -Milliseconds 400
    }
    Write-Log ("主程序 PID {0} 已退出或超时" -f $waitPid)
}

# 2) 结束残留进程
Stop-DoroProcesses

# 3) 关掉开机自启，避免卸载后 Windows 还想拉起一个不存在的 exe
Remove-AutoStart

# 4) 快捷方式 / 插件副本 / 个人数据
if ($removeLnk) { Remove-DoroShortcuts }
if ($removeExt) { [void](Remove-TreeSafe $ExtDir '插件副本') }
if ($removeUser) {
    [void](Remove-TreeSafe $UserDir '个人数据')
    # 插件副本可能就在 LocalDir 下，个人数据选删时把空壳也收掉
    if (Test-Path -LiteralPath $LocalDir) {
        $left = @(Get-ChildItem -LiteralPath $LocalDir -Force -ErrorAction SilentlyContinue)
        if ($left.Count -eq 0) { [void](Remove-TreeSafe $LocalDir '空的本地数据目录') }
    }
} elseif ($removeExt -and (Test-Path -LiteralPath $LocalDir)) {
    $left = @(Get-ChildItem -LiteralPath $LocalDir -Force -ErrorAction SilentlyContinue)
    if ($left.Count -eq 0) { [void](Remove-TreeSafe $LocalDir '空的本地数据目录') }
}

# 5) 删整个安装目录（切走工作目录，否则目录被占用删不掉）
try { Set-Location -LiteralPath $root } catch { }
[void](Remove-TreeSafe $AppDir '程序目录')

# 6) 浏览器扩展：只能提醒，不能代删
if ($openExt) {
    try { Start-Process 'msedge.exe' 'edge://extensions/' | Out-Null } catch { }
}

Write-Log ("==================== 卸载结束，失败项 {0} 个 ====================" -f $script:failures.Count)

if (-not $sandbox) {
    Add-Type -AssemblyName System.Windows.Forms
    if ($script:failures.Count -eq 0) {
        $msg = ('Doro 智能安全桌宠已卸载完成。' + "`r`n`r`n" +
                '已清理：程序目录、开机自启、相关进程' +
                $(if ($removeUser) { '、个人配置与模型' } else { '' }) +
                $(if ($removeExt) { '、插件副本' } else { '' }) +
                $(if ($removeLnk) { '、快捷方式' } else { '' }) + '。' + "`r`n`r`n" +
                '别忘了：浏览器里加载过的 WebRiskGuard 扩展需要你到' + "`r`n" +
                'edge://extensions → 手动点「移除」（浏览器不允许程序代删）。')
        [void][System.Windows.Forms.MessageBox]::Show($msg, 'Doro 卸载完成', 'OK', 'Information')
    } else {
        $msg = ('卸载基本完成，但有 {0} 项没能自动删除：' + "`r`n`r`n" + '{1}' + "`r`n`r`n" +
                '可以重启电脑后重新运行一次卸载，或按日志里的路径手动删除。' + "`r`n" +
                '日志：{2}') -f $script:failures.Count, ($script:failures -join '、'), $logPath
        [void][System.Windows.Forms.MessageBox]::Show($msg, 'Doro 卸载（部分未完成）', 'OK', 'Warning')
    }
}

Remove-SelfTemp
exit $(if ($script:failures.Count -gt 0) { 1 } else { 0 })
