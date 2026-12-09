# agent-commit/ui/picker-state.ps1
# The picker state: the records load at once; drift, unlisted files, remote,
# version and a fetch are filled in by small steps between key presses
# (Invoke-UiBackgroundStep), and the commit plan of the current selection is
# built on a background thread, so keys always react at once. Also the
# one-line summary of a record.
# Loaded by agent-commit.ps1.

function New-UiState($Store) {
    return [pscustomobject]@{
        Store        = $Store
        Records      = @()
        Cursor       = 0
        Selected     = (New-Object 'System.Collections.Generic.HashSet[int]')
        Drift        = @{}
        Overlaps     = @{}
        Unclaimed    = $null
        Remote       = $null
        RemoteFresh  = $false
        Head         = $null
        Version      = $null
        VersionKnown = $false
        Legacy       = 0
        Fetch        = $null
        FetchOk      = $false
        FetchedAt    = [datetime]::MinValue
        Pool         = $null
        Job          = $null
        Dying        = [System.Collections.Generic.List[object]]::new()
        Plan         = $null
        PlanKey      = ''
        Message      = ''
        MessageColor = 'Yellow'
    }
}

function Update-UiState($State) {
    # Reload the records (fast); everything slower is refreshed in the background.
    $script:TreeCache = @{}
    $records = @(Get-PendingRecords $State.Store)
    $State.Records = $records
    $State.Drift = @{}
    $State.Overlaps = @{}
    foreach ($record in $records) { $State.Overlaps[$record.id] = @(Get-OverlappingRecords $record $records) }
    foreach ($id in @($State.Selected)) {
        if (-not ($records | Where-Object { $_.id -eq $id })) { [void]$State.Selected.Remove($id) }
    }
    if ($State.Cursor -ge $records.Count) { $State.Cursor = [Math]::Max(0, $records.Count - 1) }
    $State.Head = Get-HeadCommit
    $State.Unclaimed = $null
    $State.RemoteFresh = $false
    $State.VersionKnown = $false
    $State.Legacy = Get-LegacyChangeSetCount
}

function Get-RecordsKey([object[]]$Records) {
    return (@($Records | ForEach-Object { "$($_.id):$($_.revision)" }) -join ',')
}

function Get-UiSelection($State) {
    # The records Enter reviews: the selected ones, else the one at the cursor.
    $chosen = @($State.Records | Where-Object { $State.Selected.Contains($_.id) })
    if ($chosen.Count -eq 0 -and $State.Records.Count -gt 0) { $chosen = @($State.Records[$State.Cursor]) }
    return , $chosen
}

function Get-UiPlanKey($State, [object[]]$Chosen) {
    # A plan stays valid while HEAD, the chosen records and the other pending
    # records (they feed the review's warnings) are unchanged.
    return "$($State.Head)|$(Get-RecordsKey $Chosen)|$(Get-RecordsKey $State.Records)"
}

# Runs on the background thread: the tool's own source, then the plan and its
# review warnings. Gets copies of the few script-scope values it needs.
$script:PlanJobScript = {
    param($Source, $Repo, $Store, $Records, $AllRecords, $Progress)
    Set-StrictMode -Version Latest
    $ErrorActionPreference = 'Stop'
    . ([scriptblock]::Create($Source))
    $script:RepoRoot = $Repo.RepoRoot
    $script:GitDir = $Repo.GitDir
    $script:CommonDir = $Repo.CommonDir
    $script:GitExe = $Repo.GitExe
    $script:ToolRoot = $Repo.ToolRoot
    $plan = New-CommitPlan -Store $Store -Records $Records -OnStep { param($b) $Progress.Next = $b.Next }
    $ids = @($plan.Steps | ForEach-Object { $_.Record.id })
    foreach ($step in $plan.Steps) {
        if (-not $step.Tree.Conflict) { $step.Warnings = Get-StepWarnings $Store $step $AllRecords $ids }
    }
    $Progress.Next = $Records.Count
    , $plan
}

function Start-UiPlanJob($State, [object[]]$Chosen, [string]$Key) {
    Stop-UiPlanJob $State
    if (-not $State.Pool) {
        $State.Pool = [runspacefactory]::CreateRunspacePool(1, 3)
        $State.Pool.Open()
    }
    $progress = [hashtable]::Synchronized(@{ Next = 0; Count = $Chosen.Count })
    $repo = @{ RepoRoot = $script:RepoRoot; GitDir = $script:GitDir; CommonDir = $script:CommonDir; GitExe = $script:GitExe; ToolRoot = $script:ToolRoot }
    $ps = [powershell]::Create()
    $ps.RunspacePool = $State.Pool
    [void]$ps.AddScript($script:PlanJobScript.ToString()).AddArgument($script:AgentCommitSource).AddArgument($repo).AddArgument($State.Store).AddArgument($Chosen).AddArgument($State.Records).AddArgument($progress)
    $State.Job = [pscustomobject]@{ PS = $ps; Handle = $ps.BeginInvoke(); Key = $Key; Progress = $progress }
}

function Stop-UiPlanJob($State) {
    # Abandon the running build: it is told to stop and disposed once it has.
    $job = $State.Job
    $State.Job = $null
    if (-not $job) { return }
    if ($job.Handle.IsCompleted) { $job.PS.Dispose(); return }
    try { [void]$job.PS.BeginStop($null, $null) } catch { }
    $State.Dying.Add($job)
}

function Clear-UiDyingJobs($State) {
    foreach ($job in @($State.Dying)) {
        if ($job.Handle.IsCompleted -or @('Stopped', 'Completed', 'Failed') -contains [string]$job.PS.InvocationStateInfo.State) {
            try { $job.PS.Dispose() } catch { }
            [void]$State.Dying.Remove($job)
        }
    }
}

function Receive-UiPlanJob($State) {
    # Take the finished build's plan; a failed build leaves Plan empty (Enter
    # then builds in the foreground, which shows the error).
    $job = $State.Job
    $State.Job = $null
    $State.Plan = $null
    try {
        $out = $job.PS.EndInvoke($job.Handle)
        if ($out.Count -gt 0) { $State.Plan = $out[0] }
    } catch { } finally {
        $job.PS.Dispose()
    }
}

function Wait-UiPlan($State, [object[]]$Chosen) {
    # The plan for $Chosen: the background one if it is (being) built for
    # exactly this, else built here, with progress.
    $key = Get-UiPlanKey $State $Chosen
    if ($State.PlanKey -eq $key) {
        $job = $State.Job
        if ($job) {
            $shown = -1
            while (-not $job.Handle.IsCompleted) {
                $next = [int]$job.Progress.Next
                if ($next -ne $shown -and $next -lt $Chosen.Count) {
                    Write-Parts @("  Building commit $($next + 1)/$($Chosen.Count)  ", 'DarkGray', "#$($Chosen[$next].id)  $($Chosen[$next].title)", 'Gray')
                    $shown = $next
                }
                Start-Sleep -Milliseconds 50
            }
            Receive-UiPlanJob $State
        }
        if ($State.Plan) { return $State.Plan }
    }
    Stop-UiPlanJob $State
    $plan = New-CommitPlan -Store $State.Store -Records $Chosen -OnStep {
        param($b)
        if ($b.Next -lt $Chosen.Count) {
            Write-Parts @("  Building commit $($b.Next + 1)/$($Chosen.Count)  ", 'DarkGray', "#$($Chosen[$b.Next].id)  $($Chosen[$b.Next].title)", 'Gray')
        }
    }
    $State.PlanKey = $key
    $State.Plan = $plan
    return $plan
}

function Wait-UiFetch($State) {
    # Before a review: a fetch from the last minute counts; a running one is
    # waited for; otherwise (or after a failed background fetch, which may
    # need a login) fetch in the console.
    if ($State.Fetch) {
        Write-Host "  Fetching $($State.Remote.Remote)..." -ForegroundColor DarkGray
        if ($State.Fetch.WaitForExit(120000)) { [void](Complete-UiFetch $State) }
    }
    if ($State.FetchOk -and ([datetime]::UtcNow - $State.FetchedAt).TotalSeconds -lt 60) { return $true }
    $remote = Get-RemoteInfo
    $ok = Invoke-Fetch $remote
    $State.FetchOk = $ok
    $State.FetchedAt = [datetime]::UtcNow
    return $ok
}

function Complete-UiFetch($State) {
    $proc = $State.Fetch
    if (-not $proc -or -not $proc.HasExited) { return $false }
    $State.FetchOk = $proc.ExitCode -eq 0
    $State.FetchedAt = [datetime]::UtcNow
    $proc.Dispose()
    $State.Fetch = $null
    $State.RemoteFresh = $false
    return $true
}

function Stop-UiBackground($State) {
    Stop-UiPlanJob $State
    foreach ($job in @($State.Dying)) { try { $job.PS.Dispose() } catch { } }
    $State.Dying.Clear()
    if ($State.Pool) { try { $State.Pool.Close(); $State.Pool.Dispose() } catch { }; $State.Pool = $null }
    if ($State.Fetch) {
        try { if (-not $State.Fetch.HasExited) { $State.Fetch.Kill() } } catch { }
        $State.Fetch = $null
    }
}

function Invoke-UiBackgroundStep($State, [switch]$NoPlan) {
    # Do one small piece of pending work. Returns 'screen' when the main
    # screen shows something new, 'quiet' for work it does not show (the
    # commit plan of the selection), $null when there is nothing left to do.
    if (-not $State.RemoteFresh) {
        $State.Remote = Get-RemoteInfo
        $State.RemoteFresh = $true
        return 'screen'
    }
    if ($State.Fetch) {
        if (Complete-UiFetch $State) { return 'screen' }
    } elseif ($State.Remote.Remote -and ([datetime]::UtcNow - $State.FetchedAt).TotalSeconds -ge 60) {
        $State.Fetch = Start-BackgroundFetch $State.Remote
        if (-not $State.Fetch) { $State.FetchedAt = [datetime]::UtcNow }
        return 'quiet'
    }
    if (-not $State.VersionKnown) {
        $State.Version = $null
        if ($State.Head) { $State.Version = Get-VersionAt $State.Head }
        $State.VersionKnown = $true
        return 'screen'
    }
    foreach ($record in $State.Records) {
        if (-not $State.Drift.ContainsKey($record.id)) {
            $State.Drift[$record.id] = Get-RecordDrift $record
            return 'screen'
        }
    }
    if ($null -eq $State.Unclaimed) {
        try { $State.Unclaimed = @(Get-UnclaimedChanges $State.Records $script:RepoRoot) } catch { $State.Unclaimed = @() }
        return 'screen'
    }
    if ($NoPlan) { return $null }

    # The commit plan of the selection, built on a background thread, so
    # Enter can show the review at once.
    Clear-UiDyingJobs $State
    $chosen = Get-UiSelection $State
    if ($chosen.Count -eq 0) { Stop-UiPlanJob $State; $State.PlanKey = ''; $State.Plan = $null; return $null }
    $key = Get-UiPlanKey $State $chosen
    if ($State.PlanKey -ne $key) {
        $State.PlanKey = $key
        $State.Plan = $null
        Start-UiPlanJob $State $chosen $key
        return 'quiet'
    }
    if ($State.Job -and $State.Job.Handle.IsCompleted) {
        Receive-UiPlanJob $State
        return 'quiet'
    }
    return $null
}

function Get-RecordSummary($State, $Record) {
    # One-line status of a record for the list: text and color.
    $parts = New-StringList
    $parts.Add($Record.agent)
    $parts.Add($Record.task)
    $parts.Add("$(@($Record.files).Count) file(s) $(Get-RecordStats $Record)")
    $parts.Add("bump $($Record.bump)")
    $age = Format-Age $Record.updatedAt
    if ($age) { $parts.Add($age) }
    if (-not (Test-SamePath $Record.worktree $script:RepoRoot)) { $parts.Add("worktree $(Get-WorktreeLabel $Record)") }
    $flags = New-StringList
    $drift = $State.Drift[$Record.id]
    if ($drift -and -not $drift.Known) { $flags.Add('its folder no longer exists') }
    elseif ($drift -and $drift.Paths.Count -gt 0) { $flags.Add("$($drift.Paths.Count) file(s) changed after prepare") }
    $overlaps = @()
    if ($State.Overlaps.ContainsKey($Record.id)) { $overlaps = @($State.Overlaps[$Record.id]) }
    if ($overlaps.Count -gt 0) { $flags.Add('shares files with ' + ((@($overlaps | ForEach-Object { '#' + $_.Record.id })) -join ', ')) }
    $text = $parts -join ' | '
    if ($flags.Count -gt 0) { return @("$text | ! $($flags -join ', ')", 'Yellow') }
    return @($text, 'DarkGray')
}
