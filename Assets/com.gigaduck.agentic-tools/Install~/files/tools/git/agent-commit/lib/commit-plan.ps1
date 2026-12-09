# agent-commit/lib/commit-plan.ps1
# Commit messages and the commit plan: one commit object per record chained on
# HEAD, without moving any ref.
# Loaded by agent-commit.ps1.

function Get-CommitMessage($Record) {
    $message = $Record.title.Trim()
    $body = $Record.description.Trim()
    if ($body) { $message += "`n`n" + ($body -replace "`r`n?", "`n") }
    if ($Record.agent.Trim()) { $message += "`n`nAgent: " + $Record.agent.Trim() }
    return $message + "`n"
}

function New-PlanBuilder {
    # A commit plan built one record at a time (Step-PlanBuilder), so the
    # picker can build it in the background between key presses. Chains one
    # commit per record (in the given order) on top of HEAD. Records that
    # touch the same files are merged file by file (the newer capture wins
    # overlapping lines); only a record whose snapshot is lost is skipped and
    # stays pending. The commits exist only as objects until
    # Complete-CommitPlan moves the branch. Close-PlanBuilder when done.
    param($Store, [object[]]$Records)
    $head = Get-HeadCommit
    if (-not $head) { throw 'This repository has no commits yet; make the first commit manually.' }
    $plan = [pscustomobject]@{
        Head         = $head
        Final        = $head
        Branch       = (Get-CurrentBranch)
        Steps        = [System.Collections.Generic.List[object]]::new()
        CommitCount  = 0
        StartVersion = (Get-VersionAt $head)
        EndVersion   = $null
    }
    return [pscustomobject]@{
        Store     = $Store
        Plan      = $plan
        Records   = @($Records)
        Next      = 0
        Parent    = $head
        State     = $null
        TempIndex = (New-TempFilePath '.index')
        Context   = (New-MergeContext $Store)
        Done      = $false
    }
}

function Step-PlanBuilder($Builder) {
    # Add the next record's commit to the plan; finish the plan after the last.
    if ($Builder.Done) { return }
    $plan = $Builder.Plan
    if ($Builder.Next -lt $Builder.Records.Count) {
        $record = $Builder.Records[$Builder.Next]
        $Builder.Next++
        $parent = $Builder.Parent
        $tree = New-RecordTree -Store $Builder.Store -Record $record -Parent $parent -TempIndex $Builder.TempIndex -Context $Builder.Context -ParentState $Builder.State
        # The temporary index now holds this step's tree (or still the parent's).
        if ($tree.Tree) { $Builder.State = [pscustomobject]@{ Tree = $tree.Tree; Version = $tree.NewVersion } }
        else { $Builder.State = [pscustomobject]@{ Tree = $tree.ParentTree; Version = $tree.OldVersion } }
        $step = [pscustomobject]@{ Record = $record; Revision = $record.revision; Parent = $parent; Tree = $tree; Commit = $null; Empty = $false; Warnings = $null }
        if (-not $tree.Conflict) {
            if (-not $tree.Tree) {
                $step.Empty = $true
            } else {
                $messageFile = New-TempFilePath '.msg'
                try {
                    [System.IO.File]::WriteAllBytes($messageFile, $script:Utf8NoBom.GetBytes((Get-CommitMessage $record)))
                    $step.Commit = (Invoke-Git -Arguments @('commit-tree', $tree.Tree, '-p', $parent, '-F', $messageFile)).Output.Trim()
                } finally {
                    Remove-FileQuietly $messageFile
                }
                $Builder.Parent = $step.Commit
                $plan.CommitCount++
            }
        }
        $plan.Steps.Add($step)
        return
    }
    $plan.Final = $Builder.Parent
    $plan.EndVersion = $plan.StartVersion
    if ($Builder.State) { $plan.EndVersion = $Builder.State.Version }
    Close-PlanBuilder $Builder
    $Builder.Done = $true
}

function Close-PlanBuilder($Builder) {
    if ($Builder) { Remove-TempIndex $Builder.TempIndex }
}

function New-CommitPlan {
    # The whole plan at once (see New-PlanBuilder).
    param($Store, [object[]]$Records, [scriptblock]$OnStep)
    $builder = New-PlanBuilder -Store $Store -Records $Records
    try {
        while (-not $builder.Done) {
            if ($OnStep) { & $OnStep $builder }
            Step-PlanBuilder $builder
        }
    } finally {
        Close-PlanBuilder $builder
    }
    return $builder.Plan
}
