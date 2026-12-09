# agent-commit/lib/record-tree.ps1
# Building the tree of one record on top of a parent commit: every file of the
# record is merged into the parent on its own (3-way, from the record's base),
# so records that touch the same files never block each other. Where both sides
# changed the same lines, or a file cannot be merged line by line (binary,
# deleted on one side), the newer capture wins. Two captures of one folder
# need no line merge at all: agents share that folder's files, so the newer
# capture already holds the older one's edits and its whole file is kept.
# Then the version bump.
# Loaded by agent-commit.ps1.

function New-MergeContext($Store) {
    # One per commit plan: path -> where the parent's content of that path was
    # captured (Time, Folder, Id), so a later step knows which side is newer.
    return [pscustomobject]@{ Store = $Store; Sources = (New-PathMap); Applied = $null }
}

function Get-CaptureTime($Value) {
    $time = ConvertFrom-IsoTime ([string]$Value)
    if ($null -eq $time) { return [datetime]::MinValue }
    return $time
}

function Get-PathSource($Context, [string]$Parent, [string]$Path, [string]$ParentOid) {
    # Where the parent's content of $Path was captured: by an earlier step of
    # this plan, else by the applied record whose commit last changed it, else
    # at that commit's date. Folder is known only while the content is exactly
    # that record's snapshot (not a merge with other captures). A path no
    # commit ever touched is oldest.
    if ($Context.Sources.ContainsKey($Path)) { return $Context.Sources[$Path] }
    $source = [pscustomobject]@{ Time = [datetime]::MinValue; Folder = $null; Id = $null }
    $log = Invoke-Git -Arguments @('log', '-1', '--format=%H %ct', $Parent, '--', $Path) -Environment @{ GIT_LITERAL_PATHSPECS = '1' } -AllowFailure
    $parts = $log.Output.Trim().Split([char]' ')
    if ($log.ExitCode -eq 0 -and $parts.Count -eq 2) {
        if ($null -eq $Context.Applied) {
            $Context.Applied = @{}
            foreach ($r in @(Get-AllRecords $Context.Store)) { if ($r.status -eq 'applied' -and $r.commit) { $Context.Applied[$r.commit] = $r } }
        }
        $applied = $Context.Applied[$parts[0]]
        if ($applied) {
            $source = [pscustomobject]@{ Time = (Get-CaptureTime $applied.updatedAt); Folder = $null; Id = $applied.id }
            $file = @($applied.files | Where-Object { $_.path -eq $Path }) | Select-Object -First 1
            if ($file -and $file.oid -eq $ParentOid) { $source.Folder = $applied.worktree }
        } else {
            $source.Time = [DateTimeOffset]::FromUnixTimeSeconds([long]$parts[1]).UtcDateTime
        }
    }
    $Context.Sources[$Path] = $source
    return $source
}

function Get-EmptyBlob {
    if (-not $script:EmptyBlob) {
        $script:EmptyBlob = (Invoke-Git -Arguments @('hash-object', '-w', '--stdin') -InputText '').Output.Trim()
    }
    return $script:EmptyBlob
}

function Get-RecordTargets($Store, $Record) {
    # path -> blob id the record gives the file ('deleted' for a deletion).
    # The blobs were stored when the record was captured; if git has pruned
    # them, they are rebuilt from the saved patch on top of the record's base.
    # $null when neither is possible.
    $targets = New-PathMap
    $needed = New-StringList
    foreach ($file in @($Record.files)) {
        if ([string]::IsNullOrWhiteSpace($file.path)) { continue }
        if ($file.status -eq 'D') { $targets[$file.path] = 'deleted'; continue }
        $targets[$file.path] = [string]$file.oid
        $needed.Add([string]$file.oid)
    }
    if ($needed.Count -eq 0) { return , $targets }
    $check = Invoke-Git -Arguments @('cat-file', '--batch-check') -InputText (($needed -join "`n") + "`n") -AllowFailure
    if ($check.ExitCode -eq 0 -and $check.Output -notmatch 'missing') { return , $targets }

    $patch = Get-PatchFilePath $Store $Record
    if (-not $Record.baseSha -or -not $patch -or -not [System.IO.File]::Exists($patch)) { return $null }
    $tempIndex = New-TempFilePath '.index'
    $indexEnv = @{ GIT_INDEX_FILE = $tempIndex }
    try {
        if ((Invoke-Git -Arguments @('read-tree', $Record.baseSha) -Environment $indexEnv -AllowFailure).ExitCode -ne 0) { return $null }
        if ((Invoke-Git -Arguments @('apply', '--cached', '--whitespace=nowarn', $patch) -Environment $indexEnv -AllowFailure).ExitCode -ne 0) { return $null }
        foreach ($path in @($targets.Keys)) {
            if ($targets[$path] -eq 'deleted') { continue }
            $entry = Get-IndexEntry $path $indexEnv $script:RepoRoot
            if (-not $entry) { return $null }
            $targets[$path] = $entry.Oid
        }
        return , $targets
    } finally {
        Remove-TempIndex $tempIndex
    }
}

function Merge-RecordFiles {
    # Merge each file of the record into the temporary index (which holds
    # $Parent). Returns an error message or $null.
    param($Context, $Record, [string]$Parent, $ParentEntries, $Targets, [hashtable]$IndexEnv, $Warnings)
    $baseEntries = $null
    if ($Record.baseSha) { try { $baseEntries = Get-TreeEntries $Record.baseSha } catch { } }
    $recordTime = Get-CaptureTime $Record.updatedAt
    $lines = New-Object System.Text.StringBuilder
    $won = New-StringList; $merged = New-StringList; $lost = New-StringList; $foreign = New-StringList
    foreach ($path in @($Targets.Keys)) {
        $target = $Targets[$path]
        $parentOid = 'deleted'
        if ($ParentEntries.ContainsKey($path)) { $parentOid = $ParentEntries[$path].Oid }
        if ($target -eq $parentOid) { continue }
        $baseOid = $null
        if ($null -ne $baseEntries) {
            $baseOid = 'deleted'
            if ($baseEntries.ContainsKey($path)) { $baseOid = $baseEntries[$path].Oid }
        }
        $result = $target
        if ($baseOid -ne $parentOid) {
            # The file changed in the parent too since this record's base.
            $source = Get-PathSource $Context $Parent $path $parentOid
            $recordWins = $recordTime -ge $source.Time
            $result = $null
            $overlap = $true
            if ($source.Folder -and (Test-SamePath $source.Folder $Record.worktree) -and -not (Test-VersionFilePath $path)) {
                # Same folder: the newer capture already holds the older one's edits.
                if ($recordWins) { $result = $target; $overlap = $false } else { $result = $parentOid; $lost.Add($path) }
            } elseif ($target -ne 'deleted' -and $parentOid -ne 'deleted') {
                $mergeBase = $baseOid
                if (-not $mergeBase -or $mergeBase -eq 'deleted') { $mergeBase = Get-EmptyBlob }
                $merge = Invoke-Git -Arguments @('merge-file', '--object-id', $parentOid, $mergeBase, $target) -AllowFailure
                if ($merge.ExitCode -eq 0) {
                    $result = $merge.Output.Trim()
                    $overlap = $false
                } elseif ($merge.ExitCode -gt 0 -and $merge.ExitCode -lt 128) {
                    # Exit code = number of overlapping hunks: keep the newer side's lines there.
                    $side = '--ours'
                    if ($recordWins) { $side = '--theirs' }
                    $merge = Invoke-Git -Arguments @('merge-file', '--object-id', $side, $parentOid, $mergeBase, $target) -AllowFailure
                    if ($merge.ExitCode -eq 0) { $result = $merge.Output.Trim() }
                }
            }
            if (-not $result) {
                # Binary, deleted on one side, or not mergeable: the newer capture's whole file.
                $result = $parentOid
                if ($recordWins) { $result = $target }
            }
            if ($overlap -and -not $lost.Contains($path)) {
                if ($recordWins) { $won.Add($path) } else { $merged.Add($path) }
                if ($source.Folder -and -not (Test-SamePath $source.Folder $Record.worktree)) { $foreign.Add("$path (#$($source.Id))") }
            }
        }
        if ($result -eq $parentOid) { continue }
        $time = $recordTime
        if ($Context.Sources.ContainsKey($path) -and $Context.Sources[$path].Time -gt $time) { $time = $Context.Sources[$path].Time }
        $folder = $null
        if ($result -eq $target) { $folder = $Record.worktree }
        $Context.Sources[$path] = [pscustomobject]@{ Time = $time; Folder = $folder; Id = $Record.id }
        if ($result -eq 'deleted') {
            [void]$lines.Append('0 ' + ('0' * 40) + "`t" + $path + [char]0)
        } else {
            $mode = '100644'
            if ($ParentEntries.ContainsKey($path)) { $mode = $ParentEntries[$path].Mode }
            elseif ($null -ne $baseEntries -and $baseEntries.ContainsKey($path)) { $mode = $baseEntries[$path].Mode }
            [void]$lines.Append("$mode $result`t$path" + [char]0)
        }
    }
    if ($won.Count -gt 0) { $Warnings.Add("$($won -join ', ') also changed in an older capture; where both changed the same lines, this record's newer lines were kept.") }
    if ($merged.Count -gt 0) { $Warnings.Add("$($merged -join ', ') also changed in a newer capture; where both changed the same lines, the newer lines were kept and this record's other edits were merged in.") }
    if ($lost.Count -gt 0) { $Warnings.Add("$($lost -join ', ') was captured again later in the same folder, so that newer version (which already holds this record's edits) is kept.") }
    if ($foreign.Count -gt 0) { $Warnings.Add("$($foreign -join ', ') overlap a record captured in another folder, which could not see this record's edits: check those lines.") }
    if ($lines.Length -eq 0) { return $null }
    $apply = Invoke-Git -Arguments @('update-index', '-z', '--index-info') -Environment $IndexEnv -InputText $lines.ToString() -AllowFailure
    if ($apply.ExitCode -ne 0) {
        $message = $apply.Error.Trim()
        if (-not $message) { $message = $apply.Output.Trim() }
        return "could not be written on top of the commits before it ($message)"
    }
    return $null
}

function New-RecordTree {
    # Merge one record into $Parent in a temporary index, then write the
    # record's version bump into every version file. Nothing outside the
    # object database is written. Tree = $null means nothing is left to
    # commit. $Context (New-MergeContext) is shared by the steps of one plan.
    param($Store, $Record, [string]$Parent, [string]$TempIndex, $Context)
    $result = [pscustomobject]@{
        Tree       = $null
        ParentTree = $null
        Conflict   = $null
        Changes    = @()
        OldVersion = $null
        NewVersion = $null
        Warnings   = (New-StringList)
    }
    if (-not $Context) { $Context = New-MergeContext $Store }
    $indexEnv = @{ GIT_INDEX_FILE = $TempIndex }
    Remove-TempIndex $TempIndex
    [void](Invoke-Git -Arguments @('read-tree', $Parent) -Environment $indexEnv)
    $result.ParentTree = (Invoke-Git -Arguments @('rev-parse', "$Parent^{tree}")).Output.Trim()
    $parentEntries = Get-TreeEntries $Parent
    $result.OldVersion = Get-VersionFromEntries $parentEntries
    $result.NewVersion = $result.OldVersion

    $targets = Get-RecordTargets $Store $Record
    if ($null -eq $targets) {
        $result.Conflict = 'has lost its saved snapshot (the patch file or its git objects are gone)'
        return $result
    }
    $conflict = Merge-RecordFiles -Context $Context -Record $Record -Parent $Parent -ParentEntries $parentEntries -Targets $targets -IndexEnv $indexEnv -Warnings $result.Warnings
    if ($conflict) { $result.Conflict = $conflict; return $result }

    $tree = (Invoke-Git -Arguments @('write-tree') -Environment $indexEnv).Output.Trim()
    if ($tree -eq $result.ParentTree) { return $result }

    if ($result.OldVersion -and ($Record.bump -eq 'patch' -or $Record.bump -eq 'minor')) {
        $newVersion = Step-Version $result.OldVersion $Record.bump
        $entry = Get-IndexEntry $script:VersionFileName $indexEnv $script:RepoRoot
        if ($entry) {
            $blob = Get-BlobText $entry.Oid
            if (-not $blob.RoundTrips) {
                $result.Warnings.Add("$($script:VersionFileName) is not plain UTF-8; its version number was not updated.")
            } else {
                $text = Set-VersionInText $blob.Text $newVersion
                if ($text -cne $blob.Text) {
                    $oid = New-BlobFromText $text $blob.Bom
                    [void](Invoke-Git -Arguments @('update-index', '--cacheinfo', "$($entry.Mode),$oid,$($script:VersionFileName)") -Environment $indexEnv)
                }
            }
        }
        $result.NewVersion = $newVersion
        $tree = (Invoke-Git -Arguments @('write-tree') -Environment $indexEnv).Output.Trim()
    }
    $result.Tree = $tree

    $listed = New-PathSet
    foreach ($f in @($Record.files)) { [void]$listed.Add($f.path) }
    $diff = Invoke-Git -Arguments @('diff-tree', '-r', '--no-renames', '--name-status', '-z', $result.ParentTree, $tree)
    $tokens = @(Split-Records $diff.Output ([char]0))
    $changes = for ($i = 0; $i + 1 -lt $tokens.Count; $i += 2) {
        $path = $tokens[$i + 1]
        [pscustomobject]@{ Status = $tokens[$i].Substring(0, 1); Path = $path; FromBump = ((Test-VersionFilePath $path) -and -not $listed.Contains($path)) }
    }
    $result.Changes = @($changes)
    return $result
}
