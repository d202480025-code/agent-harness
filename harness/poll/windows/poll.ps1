# 自动领活 Windows 外壳。由计划任务每 5 分钟调用（可经一个隐藏窗口的 .vbs 包一层，或计划任务设"不管用户是否登录都运行"）。
# 只做三件事：有 PAUSE 不跑；持 poll.lock（"立即停止"等外部工具也等这把锁）；设好环境后跑 poll.py。
# 规则都在 poll.py；本机差异在 poll-config.json。本文件放在 AGENT_HOME 目录（默认 %USERPROFILE%\agent-harness）。
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (Test-Path -LiteralPath (Join-Path $root 'PAUSE')) { exit 0 }
try {
    $lock = [IO.File]::Open((Join-Path $root 'poll.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
} catch [IO.IOException] {
    if (($_.Exception.HResult -band 0xffff) -in 32, 33) { exit 0 }
    throw
}
try {
    if (Test-Path -LiteralPath (Join-Path $root 'PAUSE')) { exit 0 }
    $env:AGENT_HOME = $root
    $env:AGENT_CONFIG = 'poll-config.json'
    $env:GIT_TERMINAL_PROMPT = '0'
    $env:GCM_INTERACTIVE = 'Never'
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    $config = Get-Content -LiteralPath (Join-Path $root 'poll-config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $config.codex_exe) {  # 商店版 Codex 路径随更新变，每轮现查
        $cli = Get-Command codex.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cli) { $env:AGENT_CODEX = $cli.Source } else {
            $package = Get-AppxPackage -Name OpenAI.Codex | Sort-Object Version -Descending | Select-Object -First 1
            if ($package) { $env:AGENT_CODEX = Join-Path $package.InstallLocation 'app\resources\codex.exe' }
        }
    }
    if ($config.git_exe) { $env:Path = (Split-Path $config.git_exe) + ';' + $env:Path }
    # Python：优先 AGENT_HOME\python\python.exe（免安装版），否则 PATH 上的 python
    $python = Join-Path $root 'python\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { $python = (Get-Command python.exe -ErrorAction Stop).Source }
    # poll.py 位置：默认 AGENT_HOME\poll.py；也可用环境变量 AGENT_POLL_PY 指向仓库副本里的 harness\poll\poll.py
    $script = if ($env:AGENT_POLL_PY) { $env:AGENT_POLL_PY } else { Join-Path $root 'poll.py' }
    New-Item -ItemType Directory -Force -Path (Join-Path $root 'logs') | Out-Null
    $ErrorActionPreference = 'Continue'
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    & $python -B $script @args 2>&1 | Out-File -LiteralPath (Join-Path $root 'logs\poll-stdout.log') -Append -Encoding utf8
    $result = $LASTEXITCODE
} finally {
    $lock.Dispose()
}
exit $result
