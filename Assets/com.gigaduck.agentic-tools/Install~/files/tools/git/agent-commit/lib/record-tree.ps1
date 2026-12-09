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
    return [pscustomobject]@{ Store = $Store; Sources = (New-PathMap); Applied = @{} }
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
        $commit = $parts[0]
        if (-not $Context.Applied.ContainsKey($commit)) {
            $Context.Applied[$commit] = @(Get-AllRecords $Context.Store ('"commit"\s*:\s*"' + $commit + '"') | Where-Object { $_.status -eq 'applied' }) | Select-Object -First 1
        }
        $applied = $Context.Applied[$commit]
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

function Get-RecordTargets($Record) {
    # path -> blob id the record gives the file ('deleted' for a deletion).
    $targets = New-PathMap
    foreach ($file in @($Record.files)) {
        if ([string]::IsNullOrWhiteSpace($file.path)) { continue }
        if ($file.status -eq 'D') { $targets[$file.path] = 'deleted' } else { $targets[$file.path] = [string]$file.oid }
    }
    return , $targets
}

function Get-RecordLookup($Record, [string]$Parent, $Targets, [string[]]$Paths) {
    # One git call for a whole record: whether its blobs still exist, and the
    # entry (Mode/Oid) of each path in $Parent and in the record's base.
    # Base = $null when the base is gone.
    $lines = New-StringList
    $oids = @($Targets.Values | Where-Object { $_ -ne 'deleted' })
    foreach ($oid in $oids) { $lines.Add($oid) }
    foreach ($p in $Paths) { $lines.Add("${Parent}:$p") }
    $base = [string]$Record.baseSha
    if ($base) {
        $lines.Add($base)
        foreach ($p in $Paths) { $lines.Add("${base}:$p") }
    }
    $r = Invoke-Git -Arguments @('cat-file', '--batch-check=%(objectmode) %(objectname) %(objecttype)') -InputText (($lines -join "`n") + "`n")
    $out = @($r.Output -split "`n")
    if ($out.Count -lt $lines.Count) { throw "git cat-file answered $($out.Count) of $($lines.Count) lookups." }
    # One answer line per asked line: "<mode> <oid> <type>", or "<asked> missing".
    $found = @(for ($n = 0; $n -lt $lines.Count; $n++) {
        $f = $out[$n].Split([char]' ')
        if ($out[$n] -ceq "$($lines[$n]) missing" -or $f.Count -ne 3) { $null }
        else { [pscustomobject]@{ Mode = $f[0]; Oid = $f[1]; Type = $f[2] } }
    })
    $result = [pscustomobject]@{ TargetsOk = $true; Parent = (New-PathMap); Base = $null }
    $n = 0
    foreach ($oid in $oids) { if (-not $found[$n]) { $result.TargetsOk = $false }; $n++ }
    foreach ($p in $Paths) {
        $e = $found[$n]; $n++
        if ($e -and $e.Type -ne 'tree') { $result.Parent[$p] = [pscustomobject]@{ Path = $p; Mode = $e.Mode; Oid = $e.Oid } }
    }
    if ($base -and $found[$n]) {
        $result.Base = New-PathMap
        foreach ($p in $Paths) {
            $n++
            $e = $found[$n]
            if ($e -and $e.Type -ne 'tree') { $result.Base[$p] = [pscustomobject]@{ Path = $p; Mode = $e.Mode; Oid = $e.Oid } }
        }
    }
    return $result
}

function Restore-RecordTargets($Store, $Record, $Targets) {
    # The record's blobs were pruned by git: rebuild them from the saved
    # patch on top of the record's base. $false when that is not possible.
    $patch = Get-PatchFilePath $Store $Record
    if (-not $Record.baseSha -or -not $patch -or -not [System.IO.File]::Exists($patch)) { return $false }
    $tempIndex = New-TempFilePath '.index'
    $indexEnv = @{ GIT_INDEX_FILE = $tempIndex }
    try {
        if ((Invoke-Git -Arguments @('read-tree', $Record.baseSha) -Environment $indexEnv -AllowFailure).ExitCode -ne 0) { return $false }
        if ((Invoke-Git -Arguments @('apply', '--cached', '--whitespace=nowarn', $patch) -Environment $indexEnv -AllowFailure).ExitCode -ne 0) { return $false }
        foreach ($path in @($Targets.Keys)) {
            if ($Targets[$path] -eq 'deleted') { continue }
            $entry = Get-IndexEntry $path $indexEnv $script:RepoRoot
            if (-not $entry) { return $false }
            $Targets[$path] = $entry.Oid
        }
        return $true
    } finally {
        Remove-TempIndex $tempIndex
    }
}

function Merge-RecordFiles {
    # Decide the merged content of each file of the record on top of $Parent.
    # Returns the index lines to write (update-index -z --index-info) and the
    # resulting changes; writes nothing itself.
    param($Context, $Record, [string]$Parent, $ParentEntries, $BaseEntries, $Targets, $Warnings)
    $baseEntries = $BaseEntries
    $changes = [System.Collections.Generic.List[object]]::new()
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
        $status = 'M'
        if ($result -eq 'deleted') { $status = 'D' } elseif ($parentOid -eq 'deleted') { $status = 'A' }
        $changes.Add([pscustomobject]@{ Status = $status; Path = $path; FromBump = $false })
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
    return [pscustomobject]@{ Lines = $lines; Changes = $changes }
}

function New-RecordTree {
    # Merge one record into $Parent in a temporary index, then write the
    # record's version bump. Nothing outside the object database and the
    # temporary index is written. Tree = $null means nothing is left to
    # commit (the index is then unchanged). $Context (New-MergeContext) is
    # shared by the steps of one plan. $ParentState (Tree, Version) says the
    # temporary index already holds $Parent, as it does between the steps of
    # a plan; without it the index is (re)filled from $Parent.
    param($Store, $Record, [string]$Parent, [string]$TempIndex, $Context, $ParentState)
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
    if ($ParentState) {
        $result.ParentTree = $ParentState.Tree
        $result.OldVersion = $ParentState.Version
    } else {
        Remove-TempIndex $TempIndex
        [void](Invoke-Git -Arguments @('read-tree', $Parent) -Environment $indexEnv)
        $result.ParentTree = (Invoke-Git -Arguments @('rev-parse', "$Parent^{tree}")).Output.Trim()
        $result.OldVersion = Get-VersionAt $Parent
    }
    $result.NewVersion = $result.OldVersion

    $targets = Get-RecordTargets $Record
    $paths = @(@($targets.Keys) + $script:VersionFileName | Sort-Object -Unique)
    $lookup = Get-RecordLookup $Record $Parent $targets $paths
    if (-not $lookup.TargetsOk -and -not (Restore-RecordTargets $Store $Record $targets)) {
        $result.Conflict = 'has lost its saved snapshot (the patch file or its git objects are gone)'
        return $result
    }
    $merge = Merge-RecordFiles -Context $Context -Record $Record -Parent $Parent -ParentEntries $lookup.Parent -BaseEntries $lookup.Base -Targets $targets -Warnings $result.Warnings
    if ($merge.Lines.Length -eq 0) { return $result }
    $changes = $merge.Changes

    if ($result.OldVersion -and ($Record.bump -eq 'patch' -or $Record.bump -eq 'minor')) {
        $newVersion = Step-Version $result.OldVersion $Record.bump
        # The version file as this commit leaves it: the record's merged one, else the parent's.
        $versionOid = $null; $versionMode = '100644'
        if ($lookup.Parent.ContainsKey($script:VersionFileName)) { $versionOid = $lookup.Parent[$script:VersionFileName].Oid; $versionMode = $lookup.Parent[$script:VersionFileName].Mode }
        $own = [regex]::Match($merge.Lines.ToString(), '(?:^|\x00)(\d+) ([0-9a-f]{40})\t' + [regex]::Escape($script:VersionFileName) + '\x00')
        if ($own.Success) { $versionMode = $own.Groups[1].Value; $versionOid = $own.Groups[2].Value }
        if ($versionOid -and $versionOid -ne ('0' * 40)) {
            $blob = Get-BlobText $versionOid
            if (-not $blob.RoundTrips) {
                $result.Warnings.Add("$($script:VersionFileName) is not plain UTF-8; its version number was not updated.")
            } else {
                $text = Set-VersionInText $blob.Text $newVersion
                if ($text -cne $blob.Text) {
                    $oid = New-BlobFromText $text $blob.Bom
                    [void]$merge.Lines.Append("$versionMode $oid`t$($script:VersionFileName)" + [char]0)
                    if (-not @($changes | Where-Object { $_.Path -eq $script:VersionFileName })) {
                        $changes.Add([pscustomobject]@{ Status = 'M'; Path = $script:VersionFileName; FromBump = $true })
                    }
                }
            }
        }
        $result.NewVersion = $newVersion
    }

    $apply = Invoke-Git -Arguments @('update-index', '-z', '--index-info') -Environment $indexEnv -InputText $merge.Lines.ToString() -AllowFailure
    if ($apply.ExitCode -ne 0) {
        $message = $apply.Error.Trim()
        if (-not $message) { $message = $apply.Output.Trim() }
        $result.Conflict = "could not be written on top of the commits before it ($message)"
        $result.NewVersion = $result.OldVersion
        return $result
    }
    $result.Tree = (Invoke-Git -Arguments @('write-tree') -Environment $indexEnv).Output.Trim()
    $result.Changes = @($changes)
    return $result
}
