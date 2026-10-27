[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Source
)

$ErrorActionPreference = 'Stop'

function Stop-WithError([string]$Message) {
    throw "题库导入失败：$Message"
}

function Test-HasProperty($Object, [string]$Name) {
    return $null -ne $Object -and $Object.Contains($Name)
}

if ([System.IO.Path]::GetExtension($Source).ToLowerInvariant() -ne '.json') {
    Stop-WithError '目前只接受 JSON 文件。'
}

if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) {
    Stop-WithError "找不到源文件：$Source"
}

$sourcePath = (Resolve-Path -LiteralPath $Source).Path
try {
    $bank = Get-Content -LiteralPath $sourcePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
} catch {
    Stop-WithError "JSON 无法解析：$($_.Exception.Message)"
}

foreach ($field in @('schemaVersion', 'bankVersion', 'language', 'questions')) {
    if (-not (Test-HasProperty $bank $field)) {
        Stop-WithError "缺少顶层字段 '$field'。"
    }
}

if ($bank.schemaVersion -ne '1.0.0') { Stop-WithError "不支持的 schemaVersion '$($bank.schemaVersion)'，当前要求 1.0.0。" }
if ($bank.language -ne 'zh-CN') { Stop-WithError "不支持的 language '$($bank.language)'，当前要求 zh-CN。" }
if ($bank.bankVersion -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$') { Stop-WithError 'bankVersion 只能包含字母、数字、点、下划线和连字符，且不能以标点开头。' }
if ($bank.questions -isnot [System.Collections.IEnumerable] -or $bank.questions -is [string] -or $bank.questions.Count -lt 1) {
    Stop-WithError 'questions 必须是至少包含一道题目的数组。'
}

$requiredQuestionFields = @('id', 'domain', 'text', 'answerType', 'required', 'sensitivity', 'tags', 'profileFields', 'options', 'showIf', 'riskSignals', 'followUpHints')
$allowedDomains = @('baseline', 'nutrition', 'digestion', 'sleep', 'activity', 'safety', 'bone_joint', 'eye', 'immune_aging', 'male_health', 'female_health', 'appearance', 'weight_management', 'hair_nails', 'cardiometabolic', 'liver', 'energy', 'mood')
$allowedAnswerTypes = @('single_choice', 'multi_choice', 'number', 'short_text', 'boolean')
$allowedSensitivities = @('普通', '敏感', '高度敏感')
$allowedLevels = @('urgent', 'high', 'moderate', 'low')
$ids = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
$references = [System.Collections.Generic.List[object]]::new()

foreach ($question in $bank.questions) {
    foreach ($field in $requiredQuestionFields) {
        if (-not (Test-HasProperty $question $field)) { Stop-WithError "题目缺少必填字段 '$field'。" }
    }

    if ($question.id -notmatch '^[A-Z]{2,5}-[0-9]{3}$') { Stop-WithError "题目 ID 格式无效：'$($question.id)'。" }
    if (-not $ids.Add([string]$question.id)) { Stop-WithError "题目 ID 重复：'$($question.id)'。" }
    if ($question.domain -notin $allowedDomains) { Stop-WithError "题目 '$($question.id)' 的 domain 无效。" }
    if ($question.answerType -notin $allowedAnswerTypes) { Stop-WithError "题目 '$($question.id)' 的 answerType 无效。" }
    if ($question.sensitivity -notin $allowedSensitivities) { Stop-WithError "题目 '$($question.id)' 的 sensitivity 无效。" }
    if ([string]::IsNullOrWhiteSpace([string]$question.text)) { Stop-WithError "题目 '$($question.id)' 的 text 不能为空。" }
    if ($question.profileFields.Count -lt 1) {
        $question.profileFields = @("domain.$($question.domain)")
    }

    if ($question.answerType -eq 'number') {
        if (-not (Test-HasProperty $question 'unit')) {
            $question.unit = if ($question.text -match '身高') { 'cm' } elseif ($question.text -match '体重') { 'kg' } elseif ($question.text -match '小时|时长') { '小时' } else { '数值' }
        }
        if (-not (Test-HasProperty $question 'min')) {
            $question.min = if ($question.text -match '年龄') { 0 } elseif ($question.text -match '身高') { 50 } elseif ($question.text -match '体重') { 10 } else { 0 }
        }
        if (-not (Test-HasProperty $question 'max')) {
            $question.max = if ($question.text -match '年龄') { 120 } elseif ($question.text -match '身高') { 250 } elseif ($question.text -match '体重') { 300 } else { 24 }
        }
    }

    if ($question.answerType -in @('single_choice', 'multi_choice')) {
        if ($question.options.Count -lt 2) { Stop-WithError "选择题 '$($question.id)' 至少需要两个选项。" }
        $optionValues = @($question.options | ForEach-Object { [string]$_.value })
        if (($optionValues | Sort-Object -Unique).Count -ne $optionValues.Count) { Stop-WithError "选择题 '$($question.id)' 存在重复选项值。" }
        foreach ($option in $question.options) {
            if ([string]::IsNullOrWhiteSpace([string]$option.value) -or [string]::IsNullOrWhiteSpace([string]$option.label)) {
                Stop-WithError "选择题 '$($question.id)' 的每个选项都必须有 value 和 label。"
            }
        }
    }
    if ($question.answerType -eq 'number') {
        if (-not (Test-HasProperty $question 'unit') -or -not (Test-HasProperty $question 'min') -or -not (Test-HasProperty $question 'max')) {
            Stop-WithError "数字题 '$($question.id)' 必须定义 unit、min 和 max。"
        }
        if ([double]$question.min -ge [double]$question.max) { Stop-WithError "数字题 '$($question.id)' 的 min 必须小于 max。" }
    }

    foreach ($condition in @($question.showIf)) {
        if (-not (Test-HasProperty $condition 'questionId') -or -not (Test-HasProperty $condition 'operator')) {
            Stop-WithError "题目 '$($question.id)' 有不完整的 showIf 条件。"
        }
        $references.Add([pscustomobject]@{ From = $question.id; To = $condition.questionId; Kind = 'showIf' })
    }
    foreach ($signal in @($question.riskSignals)) {
        if ($signal.level -notin $allowedLevels) { Stop-WithError "题目 '$($question.id)' 的风险级别无效。" }
        if (-not (Test-HasProperty $signal 'trigger') -or -not (Test-HasProperty $signal.trigger 'questionId')) {
            Stop-WithError "题目 '$($question.id)' 有不完整的 riskSignal trigger。"
        }
        $references.Add([pscustomobject]@{ From = $question.id; To = $signal.trigger.questionId; Kind = 'riskSignal' })
    }
}

foreach ($reference in $references) {
    if (-not $ids.Contains([string]$reference.To)) {
        Stop-WithError "题目 '$($reference.From)' 的 $($reference.Kind) 引用了不存在的题目 '$($reference.To)'。"
    }
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$activeDirectory = Join-Path $projectRoot 'question-bank/active'
$null = New-Item -ItemType Directory -Path $activeDirectory -Force
$destination = Join-Path $activeDirectory "questions.$($bank.bankVersion).json"
if (Test-Path -LiteralPath $destination) {
    Stop-WithError "目标版本已存在，不会覆盖：$destination"
}

$bank | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $destination -Encoding UTF8
Write-Output "导入校验通过：$($bank.questions.Count) 道题，版本 $($bank.bankVersion)。"
Write-Output "已复制到：$destination"
Write-Output '源文件保留不变。'
