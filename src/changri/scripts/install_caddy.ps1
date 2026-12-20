# 给长日bot 装 Caddy（一键 HTTPS 用，Windows 版）。由 install_caddy.bat 以管理员身份调用，不要单独运行。
# 做的事：下载 caddy.exe→ 注册成开机自启的 Windows 服务「ChangriCaddy」（接口模式，只在本机 127.0.0.1:2019 收配置）→ Windows 防火墙放行端口。
# 之后在设置平台的「HTTPS」页点「开通」，配置由程序推给 Caddy。重复运行是安全的（已经装了够新的不再下载）。
$ErrorActionPreference = "Continue"     # 不用 Stop：PowerShell 5 下外部程序（netsh、caddy）写一行错误输出就会被当成致命错误；要捕获的命令单独加 -ErrorAction Stop
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"

$Dir = Join-Path $env:ProgramData "ChangriCaddy"
$Exe = Join-Path $Dir "caddy.exe"
$Svc = "ChangriCaddy"

function Fail($msg) { Write-Host $msg; exit 1 }

function Get-CaddyVersion($path) {
  if (-not (Test-Path $path)) { return $null }
  $out = & $path version 2>$null
  if ($out -match "v(\d+\.\d+\.\d+)") { return [version]$Matches[1] }
  return $null
}

function Test-Api {
  try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop "http://127.0.0.1:2019/config/" | Out-Null; return $true } catch { return $false }
}

$existing = Get-Service -Name $Svc -ErrorAction SilentlyContinue
# 2019 端口上已经有一个不是我们装的 Caddy：可能在跑别人的网站，不接管
if (-not $existing -and (Test-Api)) {
  Fail "这台服务器上已经有一个 Caddy 在运行（本机 2019 端口），为了不弄坏它，脚本不接管。先停掉它再重新运行。"
}

switch ($env:PROCESSOR_ARCHITECTURE) {
  "AMD64" { $Arch = "amd64" }
  "ARM64" { $Arch = "arm64" }
  default { Fail "不认识的 CPU 架构 $($env:PROCESSOR_ARCHITECTURE)" }
}

# 下载：先走作者的服务器，再走国内镜像，最后 GitHub。国内直连官网和 GitHub 只有十几 KB/s（2026-12-01 实测），要几十分钟，人会以为死机了。
# 从哪下都核对 Caddy 官方公布的 SHA-256，对不上就不装。换版本时：版本号、两个校验值（install_caddy.sh 里也有）一起改，文件先放到作者的服务器上。
$Want = [version]"2.11.9"
$Sha = @{ amd64 = "ad93112d335ee687100c4c9f11bced16ca590377976b7fe7883882b9e797e472"; arm64 = "bdf5fa34e7f3646ee04f59634d66cbcbfa39516f08108d8661ff3ceb3913a0c7" }
$File = "caddy_$($Want)_windows_$Arch.zip"
$Sources = @(
  @("作者的服务器", "https://system.changri.work/caddy/$Want/$File"),
  @("国内镜像", "https://gh-proxy.com/https://github.com/caddyserver/caddy/releases/download/v$Want/$File"),
  @("GitHub", "https://github.com/caddyserver/caddy/releases/download/v$Want/$File")
)
$SlowKB = 40        # 连着 20 秒平均不到这么快，就换下一个地方（最后一个地方不管多慢都等）

function Get-Fast($url, $out, $last) {
  $req = [Net.HttpWebRequest]::Create($url)
  $req.Timeout = 20000; $req.ReadWriteTimeout = 30000; $req.UserAgent = "changri-bot"; $req.AllowAutoRedirect = $true
  $resp = $req.GetResponse()
  try {
    $total = $resp.ContentLength; $in = $resp.GetResponseStream(); $fs = [IO.File]::Create($out)
    try {
      $buf = New-Object byte[] 65536; $got = 0; $mark = 0; $show = -1
      $sw = [Diagnostics.Stopwatch]::StartNew(); $win = [Diagnostics.Stopwatch]::StartNew()
      while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
        $fs.Write($buf, 0, $n); $got += $n
        if ($got -gt 200MB) { throw "文件太大" }
        $pct = if ($total -gt 0) { [int][Math]::Floor($got * 100 / $total) } else { [int]($got / 1MB) }
        if ($pct -ne $show) {
          $show = $pct; $kb = [int]($got / 1024 / [Math]::Max(0.5, $sw.Elapsed.TotalSeconds))
          Write-Host -NoNewline ("`r  " + $(if ($total -gt 0) { "$pct%" } else { "$pct MB" }) + "  $kb KB/s      ")
        }
        if (-not $last -and $win.Elapsed.TotalSeconds -ge 20) {
          if (($got - $mark) / 1024 / $win.Elapsed.TotalSeconds -lt $SlowKB) { throw "太慢了" }
          $mark = $got; $win.Restart()
        }
      }
      if ($total -gt 0 -and $got -ne $total) { throw "断了" }
    } finally { $fs.Close() }
  } finally { $resp.Close(); Write-Host "" }
}

function Get-Caddy($zip) {
  for ($k = 0; $k -lt $Sources.Count; $k++) {
    $name, $url = $Sources[$k]
    Write-Host "下载 Caddy（18 MB，从$name）……"
    try { Get-Fast $url $zip ($k -eq $Sources.Count - 1) } catch { Write-Host $(if ("$_" -match "太慢") { "  太慢了，换一个地方。" } else { "  没下成，换一个地方。" }); continue }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash -ne $Sha[$Arch]) { Write-Host "  文件不对，不用这一份。"; continue }
    return $true
  }
  Remove-Item -LiteralPath $zip -ErrorAction SilentlyContinue
  return $false
}

New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$tmp = Join-Path $Dir "caddy.download.exe"
$v = Get-CaddyVersion $Exe
if ($v -and $v -ge $Want) {
  Write-Host "已经有 Caddy $v，不用再下载。"
} else {
  $zip = Join-Path $Dir "caddy.zip"; $unz = Join-Path $Dir "unzip"
  try { if (Test-Path $tmp) { Remove-Item $tmp -Force -ErrorAction Stop } } catch { Fail "另一个安装窗口还在下载：先把它关掉，再运行这个文件。" }
  if (-not (Get-Caddy $zip)) { Fail "三个地方都没能下载到 Caddy。看看这台服务器能不能上网，过一会儿再运行一次。" }
  Remove-Item $unz -Recurse -ErrorAction SilentlyContinue
  try {
    Expand-Archive -LiteralPath $zip -DestinationPath $unz -Force -ErrorAction Stop
    Move-Item -Force -ErrorAction Stop (Join-Path $unz "caddy.exe") $tmp
  } catch { Fail "解压失败：$($_.Exception.Message)" }
  Remove-Item $zip, $unz -Recurse -ErrorAction SilentlyContinue
  $v = Get-CaddyVersion $tmp
  if (-not $v) { Remove-Item $tmp -ErrorAction SilentlyContinue; Fail "下载的文件不能运行（可能被杀毒软件拦了）。" }

  if ($existing -and $existing.Status -ne "Stopped") { Stop-Service -Name $Svc -Force; Start-Sleep -Seconds 2 }
  try { Move-Item -Force -ErrorAction Stop $tmp $Exe } catch { Fail "替换 caddy.exe 失败（可能还在运行）：$($_.Exception.Message)" }
  Write-Host "已装好 Caddy $v（$Exe）。"
}

if (-not $existing) {
  # Caddy 自己支持作为 Windows 服务运行；--resume 记住设置平台推过来的配置，重启后照旧
  # 用 New-Service 而不是 sc.exe：Windows PowerShell 5 给外部程序传带引号的参数会传坏
  try {
    New-Service -ErrorAction Stop -Name $Svc -BinaryPathName "`"$Exe`" run --resume" -StartupType Automatic `
      -DisplayName "Caddy（长日bot 的 HTTPS）" -Description "长日bot 的 HTTPS。配置由设置平台通过本机 127.0.0.1:2019 下发，不要手动改。" | Out-Null
  } catch { Fail "注册 Windows 服务失败：$($_.Exception.Message)" }
  & sc.exe failure $Svc reset= 86400 actions= restart/5000/restart/5000/restart/30000 | Out-Null
}
try { Start-Service -Name $Svc -ErrorAction Stop } catch { Fail "Caddy 服务没能启动：$($_.Exception.Message)" }
Start-Sleep -Seconds 3
if (-not (Test-Api)) { Fail "Caddy 没有正常启动。打开「事件查看器 → Windows 日志 → 应用程序」看看 Caddy 的报错。" }

# Windows 防火墙：80 和 443（证书验证，有一个能通就行）、5443（设置平台 https）、6092-6199（各机器人小手机的 https）
& netsh advfirewall firewall delete rule name="ChangriHTTPS" 2>$null | Out-Null
& netsh advfirewall firewall add rule name="ChangriHTTPS" dir=in action=allow protocol=TCP localport="80,443,5443,6092-6199" | Out-Null
if ($LASTEXITCODE -eq 0) { Write-Host "已在 Windows 防火墙放行 80、443、5443、6092-6199。" }

Write-Host ""
Write-Host "Caddy 已就绪。回到设置平台的「HTTPS」页刷新，点「开通 HTTPS」。"
Write-Host "别忘了到云服务商的安全组放行 80、443 和 5443（以及小手机的 https 端口，页面上会列出来）。"
Write-Host "停用：sc.exe stop $Svc　　卸载：sc.exe delete $Svc，再删掉 $Dir"
