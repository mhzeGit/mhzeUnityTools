# agent-commit/lib/record-relations.ps1
# How records relate to the files on disk and to each other: drift after
# prepare, shared files, and one snapshot already containing another.
# Loaded by agent-commit.ps1.

function Get-RecordDrift($Record) {
    # Files whose content in the record's folder differs from what was
    # captured. Known = $false when that folder no longer exists.
    $result = [pscustomobject]@{ Known = $false; Paths = (New-StringList) }
    $root = $Record.worktree
    if (-not $root -or -not [System.IO.Directory]::Exists($root)) { return $result }
    try {
        $files = @($Record.files)
        $existing = @($files | Where-Object { [System.IO.File]::Exists((Get-RepoFullPath $_.path $root)) } | ForEach-Object { $_.path })
        $oids = Get-WorkingTreeOids $existing $root
        foreach ($file in $files) {
            if (-not $file.wtOid) { continue }
            $current = 'deleted'
            if ($oids.ContainsKey($file.path)) { $current = $oids[$file.path] }
            if ($current -ne $file.wtOid) { $result.Paths.Add($file.path) }
        }
        $result.Known = $true
    } catch { }
    return $result
}

function Get-OverlappingRecords($Record, [object[]]$Records) {
    # Other records that list at least one of this record's files.
    $mine = New-PathSet
    foreach ($f in @($Record.files)) { [void]$mine.Add($f.path) }
    foreach ($other in @($Records)) {
        if ($null -eq $other -or $other.id -eq $Record.id) { continue }
        $shared = @(@($other.files) | Where-Object { $mine.Contains($_.path) } | ForEach-Object { $_.path })
        if ($shared.Count -gt 0) { [pscustomobject]@{ Record = $other; Paths = $shared } }
    }
}

function Test-RecordContains($Outer, $Inner, [string[]]$Paths) {
    # True when $Inner's changes to $Paths are already inside $Outer's
    # snapshot: the same content, or a later capture of the same folder
    # (agents share its files, so it saw $Inner's edits on disk).
    if ((Test-SamePath $Outer.worktree $Inner.worktree) -and (Get-CaptureTime $Outer.updatedAt) -ge (Get-CaptureTime $Inner.updatedAt)) { return $true }
    foreach ($p in @($Paths)) {
        $a = @(@($Outer.files) | Where-Object { $_.path -eq $p }) | Select-Object -First 1
        $b = @(@($Inner.files) | Where-Object { $_.path -eq $p }) | Select-Object -First 1
        if (-not $a -or -not $b -or $a.status -ne $b.status -or $a.oid -ne $b.oid) { return $false }
    }
    return $true
}
