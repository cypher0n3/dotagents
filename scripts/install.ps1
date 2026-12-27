#requires -Version 7.0

<#
.SYNOPSIS
    Install this repository's skills, agents, and instructions into the agent
    tools that read them, on Windows without administrator rights.

.DESCRIPTION
    The Unix installer (scripts/install.sh) uses symbolic links. On Windows a
    symbolic link needs administrator rights or Developer Mode, so where it
    cannot make one this script picks a link type that does not:

      - Directory targets use a junction (mklink /J equivalent). Junctions need
        no elevation and can point across local volumes, so editing a file in
        this clone still changes what every tool reads. PowerShell on other
        systems has no junctions, so there they use a symbolic link.
      - Skills get one junction per skill inside a real directory each tool
        owns, so a skill a tool writes there itself never lands in this clone.
        An older install that linked skills/ as a whole is migrated to a real
        directory. A skills/ entry without a SKILL.md is never linked; it is
        reported, since it is usually content a tool wrote through that older
        link. A _-prefixed entry such as _lib is a shared library, neither
        linked nor reported. A link to a skill that no longer exists is
        reported and left in place.
      - Single-file targets use a symbolic link, as the Unix installer does,
        whenever Windows allows one (Developer Mode or an elevated shell); the
        installer tests this once and reports which link type it used.
        Otherwise they use a hard link on the same volume, which needs no
        elevation, and a copy when the clone and the home directory are on
        different volumes, where a hard link is impossible.

    Copies can drift, and so can hard links: regenerating agents, or a git
    checkout that updates a file, replaces the file in this clone rather than
    editing it, which leaves the installed link holding the old content. The
    file path compares SHA-256 hashes: an identical file is reported as up to
    date and left alone. A file that differs is refreshed when its content is
    still what this installer last placed there, as recorded in
    install-state.json under %LOCALAPPDATA%\dotagents, and is otherwise
    replaced only when -Force is given. Pass -Copy to force the copy strategy
    for files even when a link would work.

    Before any agent step, the installer runs .ci_scripts/generate_agents.py,
    the same Python code `just ci` runs, to build generated/ from
    agent_sources/. Without Python it skips the agent steps. The generated
    Claude Code, Codex, and Cursor agents are installed one file at a time into
    ~/.claude/agents, ~/.codex/agents, and ~/.cursor/agents. Each generated
    Hermes personality is set in Hermes config through its CLI; one this
    installer did not set, or one changed since, is replaced only with -Force.

    Xorc reads ~/.agents itself: AGENTS.md as global instructions, skills/, and
    agent_sources/. A clone at ~/.agents needs nothing. For a clone anywhere
    else, when Xorc's configuration folder exists, the installer links
    AGENTS.md and each skill into ~/.agents one at a time, and agent_sources/
    as a whole, so an agent added to the clone appears without reinstalling
    and a model Xorc saves with /model is written into the clone.
    AGENTS.override.md holds this repository's own rules and is never linked.
    This does not claim that Xorc supports Windows; the step only acts where a
    Xorc configuration already exists.

    External skills, listed in an untracked external-skills.yaml, and private
    skills, in private-skills/, are prepared before any skill is linked.
    scripts/external_skills.py plans them, and this script carries out
    the plan; without Python the step is skipped. The rules, also for skills/
    links that other tools manage, are in docs/specs/external-skills.md
    and docs/specs/private-forks.md.

    An existing real file or directory that this repository did not create is
    never overwritten unless -Force is given.

.PARAMETER DryRun
    Print the changes that would be made and change nothing.

.PARAMETER Force
    Replace an existing link, or a copied file whose contents differ, that
    points somewhere other than this clone.

.PARAMETER Copy
    Copy files instead of linking them, even when a link is possible.
    Directory targets always use junctions regardless of this switch.

.PARAMETER NoStatusline
    Skip installing and configuring the Claude Code and Cursor status lines.

.PARAMETER NoAttribution
    Skip turning off agent commit and PR attribution.

.PARAMETER NoHermes
    Skip both Hermes steps: adding this repository's skills to
    skills.external_dirs, and setting the generated personalities.

.PARAMETER NoCodexAgents
    Skip installing the generated Codex agents.

.PARAMETER NoCursorAgents
    Skip installing the generated Cursor agents.

.PARAMETER NoHermesPersonalities
    Skip setting the generated Hermes personalities.

.PARAMETER NoXorc
    Skip exposing a clone outside ~/.agents to Xorc.

.PARAMETER NoPi
    Skip installing links for Pi (pi.dev).

.EXAMPLE
    .\scripts\install.ps1 -DryRun

.EXAMPLE
    .\scripts\install.ps1 -Force
#>

[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Force,
    [switch]$Copy,
    [switch]$NoStatusline,
    [switch]$NoAttribution,
    [switch]$NoHermes,
    [switch]$NoCodexAgents,
    [switch]$NoCursorAgents,
    [switch]$NoHermesPersonalities,
    [switch]$NoXorc,
    [switch]$NoPi
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# One local, filename-safe ISO timestamp and backup decision per install run.
$script:settingsBackupTimestamp = (Get-Date).ToString(
    "yyyyMMdd'T'HHmmss.ffffffzzz", [System.Globalization.CultureInfo]::InvariantCulture
).Replace(':', '')
$script:settingsBackupHandled = @{}

# --- helpers ---------------------------------------------------------------

# Expand a leading ~ to the user's home directory.
function Expand-Home {
    param([Parameter(Mandatory)][string]$Path)
    if ($Path -eq '~') { return $HOME }
    if ($Path.StartsWith('~/') -or $Path.StartsWith('~\')) {
        $Path = Join-Path $HOME $Path.Substring(2)
    }
    return $Path
}

function Write-Step {
    param([string]$Message)
    Write-Host $Message
}

function Write-Detail {
    param([string]$Message)
    Write-Host "  $Message"
}

# Absolute path of an existing item, without a trailing separator.
function Resolve-Full {
    param([Parameter(Mandatory)][string]$Path)
    return (Resolve-Path -LiteralPath $Path).Path.TrimEnd('\', '/')
}

function Get-Root {
    param([Parameter(Mandatory)][string]$Path)
    return [System.IO.Path]::GetPathRoot($Path)
}

function Get-Sha {
    param([Parameter(Mandatory)][string]$Path)
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash
}

# Reparse target (junction or symlink) of an item, or $null.
function Get-LinkTarget {
    param([Parameter(Mandatory)]$Item)
    $target = $Item.Target
    if ($null -eq $target) { return $null }
    if ($target -is [array]) { $target = $target[0] }
    if ([string]::IsNullOrEmpty($target)) { return $null }
    return ([string]$target).TrimEnd('\', '/')
}

function Ensure-Parent {
    param([Parameter(Mandatory)][string]$Path)
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        if ($DryRun) {
            Write-Detail "would create directory: $parent"
        } else {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
    }
}

# Install-DirLink <source-dir> <link-path>
# Point link-path at source-dir with a directory junction on Windows, or a
# symbolic link elsewhere, where PowerShell cannot create junctions.
function Install-DirLink {
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$Link,
        # A link into this repository pointing elsewhere is ours and is relinked, as a skill link
        # moves between a tracked skill and its private override.
        [switch]$RelinkInRepo
    )
    $source = Resolve-Full $Source
    $link = Expand-Home $Link

    if (Test-Path -LiteralPath $link) {
        $item = Get-Item -LiteralPath $link -Force
        $existing = Get-LinkTarget $item
        if ($existing) {
            if ($existing -ieq $source) {
                Write-Detail "ok: $link (already linked)"
                return
            }
            $ours = $RelinkInRepo -and (Test-InRepo $existing)
            if (-not $Force -and -not $ours) {
                Write-Detail "skip: $link points at $existing (use -Force to replace)"
                return
            }
            if ($ours) { Write-Detail "relink: $link pointed at $existing in this repository" }
            if ($DryRun) {
                Write-Detail "would remove junction: $link"
            } else {
                # Remove the reparse point without touching the target contents.
                (Get-Item -LiteralPath $link -Force).Delete()
            }
        } else {
            Write-Detail "skip: $link exists and is a real directory"
            return
        }
    }

    Ensure-Parent $link
    $kind = if ($IsWindows) { 'Junction' } else { 'SymbolicLink' }
    $label = if ($IsWindows) { 'junction' } else { 'linked' }
    if ($DryRun) {
        Write-Detail "would ${label}: $link -> $source"
    } else {
        New-Item -ItemType $kind -Path $link -Target $source | Out-Null
        Write-Detail "${label}: $link -> $source"
    }
}

# Per-user record of what this installer placed, so it can tell its own stale
# files and Hermes personalities from ones the user owns.
function Get-StatePath {
    $base = if ($IsWindows) {
        if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) { $env:LOCALAPPDATA } else { Join-Path $HOME 'AppData/Local' }
    } elseif (-not [string]::IsNullOrWhiteSpace($env:XDG_STATE_HOME)) {
        $env:XDG_STATE_HOME.Trim()
    } else {
        Join-Path $HOME '.local/state'
    }
    return Join-Path (Join-Path $base 'dotagents') 'install-state.json'
}

function Get-InstallState {
    if ($null -ne $script:installState) { return $script:installState }
    $path = Get-StatePath
    $state = @{}
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        try {
            $parsed = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json -AsHashtable
            if ($parsed -is [hashtable]) { $state = $parsed }
        } catch {
            Write-Detail "note: cannot read $path ($($_.Exception.Message)); treating nothing as installed by this script"
        }
    }
    foreach ($key in 'file_links', 'hermes_personalities') {
        if ($state[$key] -isnot [hashtable]) { $state[$key] = @{} }
    }
    $script:installState = $state
    return $state
}

function Save-InstallState {
    if ($DryRun -or -not $script:installStateChanged) { return }
    $path = Get-StatePath
    $parent = Split-Path -Parent $path
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    $temp = "$path.tmp"
    [IO.File]::WriteAllText($temp, (ConvertTo-Json -InputObject $script:installState -Depth 10) + "`n")
    Move-Item -LiteralPath $temp -Destination $path -Force
}

function Set-InstallStateEntry {
    param([string]$Section, [string]$Key, $Value)
    $state = Get-InstallState
    if ($state[$Section][$Key] -ceq $Value) { return }
    $state[$Section][$Key] = $Value
    $script:installStateChanged = $true
}

# Whether this session can create symbolic links, which on Windows needs
# Developer Mode or an elevated shell. Tested once, in a temporary directory.
function Test-SymlinkSupport {
    if ($null -ne $script:canSymlink) { return $script:canSymlink }
    $probe = Join-Path ([IO.Path]::GetTempPath()) ("dotagents-symlink-" + [guid]::NewGuid().ToString('N'))
    try {
        New-Item -ItemType Directory -Path $probe | Out-Null
        $target = Join-Path $probe 'target'
        [IO.File]::WriteAllText($target, 'probe')
        New-Item -ItemType SymbolicLink -Path (Join-Path $probe 'link') -Target $target -ErrorAction Stop | Out-Null
        $script:canSymlink = $true
    } catch {
        $script:canSymlink = $false
    } finally {
        Remove-Item -LiteralPath $probe -Recurse -Force -ErrorAction SilentlyContinue
    }
    return $script:canSymlink
}

# Whether a path lies inside this repository, so a link to it is ours.
function Test-InRepo {
    param([string]$Path)
    if ([string]::IsNullOrEmpty($Path)) { return $false }
    $full = [IO.Path]::GetFullPath($Path, $repoRoot)
    $root = [IO.Path]::GetFullPath($repoRoot).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    $comparison = if ($IsWindows) { [StringComparison]::OrdinalIgnoreCase } else { [StringComparison]::Ordinal }
    return $full.StartsWith($root, $comparison)
}

# Install-FileLink <source-file> <link-path>
# Symbolic-link link-path to source-file when this session can, as the Unix
# installer does; otherwise hard-link it on the same volume, else copy it.
function Install-FileLink {
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$Link
    )
    $source = Resolve-Full $Source
    $link = Expand-Home $Link
    $stateKey = [System.IO.Path]::GetFullPath($link)
    $sourceSha = Get-Sha $source
    $useSymlink = (-not $Copy) -and (Test-SymlinkSupport)
    $sameVolume = (Get-Root $source) -ieq (Get-Root $stateKey)
    $useCopy = $Copy -or (-not $sameVolume)

    # Get-Item also finds a symbolic link whose target is gone, which Test-Path does not.
    $item = Get-Item -LiteralPath $link -Force -ErrorAction SilentlyContinue
    if ($null -ne $item) {
        if ($item.PSIsContainer) {
            Write-Detail "skip: $link exists and is a directory"
            return
        }
        $existing = if ($item.LinkType -eq 'SymbolicLink') { Get-LinkTarget $item } else { $null }
        $recorded = (Get-InstallState)['file_links'][$stateKey]
        if ($existing) {
            if ([IO.Path]::GetFullPath($existing, (Split-Path -Parent $stateKey)) -ieq $source) {
                Write-Detail "ok: $link (already linked)"
                return
            }
            if (Test-InRepo $existing) {
                Write-Detail "relink: $link pointed at $existing in this repository"
            } elseif (-not $Force) {
                Write-Detail "skip: $link points at $existing (use -Force to replace)"
                return
            }
        } else {
            # A hard link to the same file, or a copy that still matches, shares the
            # source hash.
            $linkSha = Get-Sha $link
            $ours = $recorded -and ($recorded -ieq $linkSha)
            if ($linkSha -ieq $sourceSha -and -not ($useSymlink -and $ours)) {
                Write-Detail "ok: $link (up to date)"
                if (-not $DryRun) { Set-InstallStateEntry 'file_links' $stateKey $sourceSha.ToLowerInvariant() }
                return
            }
            # Unchanged since this installer placed it, so only the source moved on,
            # as regenerating agents or a git checkout does.
            if ($ours) {
                Write-Detail "refresh: $link (unchanged since this installer placed it)"
            } elseif (-not $Force) {
                Write-Detail "skip: $link differs from source (use -Force to replace)"
                return
            }
        }
        if ($DryRun) {
            Write-Detail "would remove file: $link"
        } else {
            Remove-Item -LiteralPath $link -Force
        }
    }

    Ensure-Parent $link
    if ($useSymlink) {
        if ($DryRun) {
            Write-Detail "would symlink: $link -> $source"
        } else {
            New-Item -ItemType SymbolicLink -Path $link -Target $source | Out-Null
            Write-Detail "symlink: $link -> $source"
            Set-InstallStateEntry 'file_links' $stateKey $sourceSha.ToLowerInvariant()
        }
        return
    }
    if ($useCopy) {
        if ($DryRun) {
            $why = if ($Copy) { '-Copy' } else { 'different volume' }
            Write-Detail "would copy ($why): $link <- $source"
        } else {
            Copy-Item -LiteralPath $source -Destination $link -Force
            Write-Detail "copied: $link <- $source"
            Set-InstallStateEntry 'file_links' $stateKey $sourceSha.ToLowerInvariant()
        }
        return
    }

    if ($DryRun) {
        Write-Detail "would hard-link: $link -> $source"
        return
    }
    try {
        New-Item -ItemType HardLink -Path $link -Target $source | Out-Null
        Write-Detail "hardlink: $link -> $source"
    } catch {
        Copy-Item -LiteralPath $source -Destination $link -Force
        Write-Detail "copied (hard link failed): $link <- $source"
    }
    Set-InstallStateEntry 'file_links' $stateKey $sourceSha.ToLowerInvariant()
}

# Report agent files in a target directory that this repository did not provide,
# and reparse points whose target is gone, removing nothing.
function Report-ExtraAgents {
    param(
        [Parameter(Mandatory)][string]$SourceDir,
        [Parameter(Mandatory)][string]$TargetDir,
        [string]$Filter = '*.md'
    )
    $target = Expand-Home $TargetDir
    if (-not (Test-Path -LiteralPath $target)) { return }

    $provided = @{}
    Get-ChildItem -LiteralPath $SourceDir -Filter $Filter |
        Where-Object { $_.Name -ne 'README.md' } |
        ForEach-Object { $provided[$_.Name] = $true }

    foreach ($entry in Get-ChildItem -LiteralPath $target -Filter $Filter -Force) {
        $linkTarget = Get-LinkTarget $entry
        if ($linkTarget -and -not (Test-Path -LiteralPath $linkTarget)) {
            Write-Detail "note: broken link left in place: $($entry.Name) -> $linkTarget"
            continue
        }
        if (-not $provided.ContainsKey($entry.Name)) {
            Write-Detail "note: agent not provided by this repository, left as is: $($entry.Name)"
        }
    }
}

# Prepare-RealDir <target-dir> <source-dir>
# Make the target a real directory and return 'ready', 'dry-migrate' (a dry run
# that would replace a link, so the directory does not exist yet), or 'skip'.
# A link to the matching source directory in this repository (skills/ or
# agents/) is the layout an older install created, so it is replaced without
# -Force. A link anywhere else needs -Force.
function Prepare-RealDir {
    param(
        [Parameter(Mandatory)][string]$TargetDir,
        [Parameter(Mandatory)][string]$SourceDir
    )
    $target = Expand-Home $TargetDir
    $migrating = $false

    if (Test-Path -LiteralPath $target) {
        $item = Get-Item -LiteralPath $target -Force
        $existing = Get-LinkTarget $item
        if ($existing) {
            if ($existing -ieq (Resolve-Full $SourceDir)) {
                Write-Detail "migrate: $target links the whole $(Split-Path -Leaf $SourceDir) directory; replacing it with a real directory"
            } elseif (Test-InRepo $existing) {
                Write-Detail "migrate: $target links $existing in this repository; replacing it with a real directory"
            } elseif ($Force) {
                Write-Detail "migrate: $target points at $existing; replacing it with a real directory"
            } else {
                Write-Detail "skip: $target points at $existing (use -Force to replace)"
                return 'skip'
            }
            if ($DryRun) { return 'dry-migrate' }
            # Remove the reparse point without touching the target contents.
            $item.Delete()
            $migrating = $true
        } elseif (-not $item.PSIsContainer) {
            Write-Detail "skip: $target exists and is not a directory"
            return 'skip'
        }
    }

    if ($migrating -or -not (Test-Path -LiteralPath $target)) {
        if ($DryRun) {
            Write-Detail "would create directory: $target"
        } else {
            New-Item -ItemType Directory -Path $target -Force | Out-Null
        }
    }
    return 'ready'
}

# Folders in skills/ that hold only stray files, such as .DS_Store, as the helper
# reports them. A removed copy leaves its stray files in such a folder.
$script:leftoverSkills = [System.Collections.Generic.List[string]]::new()

# Report links in a skills directory that point into skills/ at a skill that
# no longer exists, removing nothing.
function Report-StaleSkills {
    param([Parameter(Mandatory)][string]$TargetDir)
    $target = Expand-Home $TargetDir
    if (-not (Test-Path -LiteralPath $target)) { return }
    $source = Resolve-Full $skillsDir

    foreach ($entry in Get-ChildItem -LiteralPath $target -Force) {
        $linkTarget = Get-LinkTarget $entry
        if ($linkTarget -and $linkTarget.StartsWith($source, [System.StringComparison]::OrdinalIgnoreCase) -and
            -not (Test-Path -LiteralPath (Join-Path $linkTarget 'SKILL.md')) -and
            ($script:leftoverSkills -contains (Split-Path -Leaf $linkTarget) -or
                -not (Test-Path -LiteralPath $linkTarget))) {
            Write-Detail "note: broken link left in place: $($entry.Name) -> $linkTarget"
        }
    }
}

# Serialize a JSON object stably for before/after comparison.
function ConvertTo-Stable {
    param($Object)
    return ($Object | ConvertTo-Json -Depth 100)
}

function Read-JsonFile {
    param([Parameter(Mandatory)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return [pscustomobject]@{} }
    try {
        $raw = Get-Content -LiteralPath $Path -Raw
        if ([string]::IsNullOrWhiteSpace($raw)) { return [pscustomobject]@{} }
        return ($raw | ConvertFrom-Json)
    } catch {
        Write-Detail "skip: cannot read $Path ($($_.Exception.Message))"
        return $null
    }
}

function Set-Prop {
    param($Object, [string]$Name, $Value)
    if ($Object.PSObject.Properties[$Name]) {
        $Object.$Name = $Value
    } else {
        $Object | Add-Member -NotePropertyName $Name -NotePropertyValue $Value
    }
}

function Get-OrCreateChild {
    param($Object, [string]$Name)
    if (-not $Object.PSObject.Properties[$Name] -or $null -eq $Object.$Name -or
        $Object.$Name -isnot [System.Management.Automation.PSCustomObject]) {
        Set-Prop $Object $Name ([pscustomobject]@{})
    }
    return $Object.$Name
}

# Preserve the original bytes once, before the first write to each settings file.
function Backup-SettingsOnce {
    param([Parameter(Mandatory)][string]$Path)
    if ($DryRun -or $script:settingsBackupHandled.ContainsKey($Path)) { return }
    if (Test-Path -LiteralPath $Path) {
        $backup = "$Path.$script:settingsBackupTimestamp.bak"
        # Unlike Copy-Item, this overload atomically refuses an existing target.
        # A collision or copy failure must stop the caller before its source edit.
        [System.IO.File]::Copy($Path, $backup, $false)
        Write-Detail "backed up: $backup"
    }
    # Remember missing files too: a later mutation must not back up a file that
    # this run created with only its first settings change applied.
    $script:settingsBackupHandled[$Path] = $true
}

# Apply a mutation scriptblock to a JSON settings file, backing up and writing
# only when the mutation changes something.
function Update-JsonSettings {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Label,
        [Parameter(Mandatory)][scriptblock]$Mutate,
        [switch]$CreateParent
    )
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent) -and -not $CreateParent) {
        Write-Detail "skip: $Label is not installed"
        return
    }
    $settings = Read-JsonFile $Path
    if ($null -eq $settings) { return }

    $before = ConvertTo-Stable $settings
    & $Mutate $settings
    $after = ConvertTo-Stable $settings

    if ($before -eq $after) {
        Write-Detail "ok: $Label already configured"
        return
    }
    if ($DryRun) {
        Write-Detail "would update: $Path"
        return
    }
    Backup-SettingsOnce $Path
    Ensure-Parent $Path
    Set-Content -LiteralPath $Path -Value $after -Encoding UTF8
    Write-Detail "configured: $Path"
}

# Keep Hermes configuration writes behind its CLI, never a YAML rewrite here.
function Invoke-HermesConfig {
    param([Parameter(Mandatory)][string[]]$Arguments)
    $global:LASTEXITCODE = 0
    $output = & hermes @Arguments
    if (-not $? -or $LASTEXITCODE -ne 0) {
        throw "Hermes config command failed: $($Arguments -join ' ') (exit $LASTEXITCODE)"
    }
    return ($output -join "`n")
}

# Return the JSON Hermes prints for a config key, or 'null' when neither the
# config nor its defaults set the key, which Hermes reports as a failure.
function Get-HermesConfigJson {
    param([Parameter(Mandatory)][string]$Key)
    $global:LASTEXITCODE = 0
    $lines = @(& hermes config get $Key --json 2>&1)
    $errors = @($lines | Where-Object { $_ -is [Management.Automation.ErrorRecord] } | ForEach-Object { "$_" })
    if ($LASTEXITCODE -eq 1 -and $errors -ccontains "Config key not set: $Key") { return 'null' }
    if ($LASTEXITCODE -ne 0) {
        throw "Hermes config command failed: config get $Key --json (exit $LASTEXITCODE)"
    }
    return (@($lines | Where-Object { $_ -isnot [Management.Automation.ErrorRecord] }) -join "`n")
}

# Normalize only for comparison; preserve every existing list entry verbatim.
function Get-HermesComparisonPath {
    param([AllowEmptyString()][string]$Path, [string]$BasePath)
    $expanded = $Path.Trim()
    if ($IsWindows) { $expanded = [Environment]::ExpandEnvironmentVariables($expanded) }
    $expanded = [regex]::Replace($expanded, '\$\{(?<name>[^}]+)\}|\$(?<name>[A-Za-z_][A-Za-z0-9_]*)', {
        param($match)
        $value = [Environment]::GetEnvironmentVariable($match.Groups['name'].Value)
        if ($null -eq $value) { return $match.Value }
        return $value
    })
    if ($expanded.Length -eq 0) { $expanded = '.' }
    $expanded = Expand-Home $expanded
    return [IO.Path]::GetFullPath($expanded, $BasePath).TrimEnd('\', '/')
}

# -NoEnumerate distinguishes a JSON array from a scalar or nested array.
function ConvertFrom-HermesDirectories {
    param([AllowEmptyString()][string]$Json)
    if ($Json.Trim() -ceq 'null') { return ,@() }
    if ([string]::IsNullOrWhiteSpace($Json)) {
        throw 'Hermes skills.external_dirs must be a JSON list of strings (empty CLI output)'
    }
    $directories = ConvertFrom-Json -InputObject $Json -NoEnumerate
    if ($directories -isnot [array]) {
        throw 'Hermes skills.external_dirs must be a JSON list of strings'
    }
    foreach ($directory in $directories) {
        if ($directory -isnot [string]) {
            throw 'Hermes skills.external_dirs must be a JSON list of strings'
        }
    }
    return ,$directories
}

function Get-HermesHome {
    $hermesHome = if (-not [string]::IsNullOrWhiteSpace($env:HERMES_HOME)) {
        $env:HERMES_HOME.Trim()
    } elseif ($IsWindows) {
        if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            Join-Path $env:LOCALAPPDATA 'hermes'
        } else {
            Join-Path $HOME 'AppData/Local/hermes'
        }
    } else {
        Join-Path $HOME '.hermes'
    }
    return [IO.Path]::GetFullPath((Expand-Home $hermesHome), (Get-Location).ProviderPath)
}

# Return the Hermes config path, or $null after reporting why Hermes is skipped.
function Get-HermesConfig {
    param([Parameter(Mandatory)][string]$HermesHome)
    $config = Join-Path $HermesHome 'config.yaml'
    if (-not (Test-Path -LiteralPath $config -PathType Leaf)) {
        Write-Detail "skip: Hermes config does not exist: $config"
        return $null
    }
    if (-not (Get-Command hermes -ErrorAction SilentlyContinue)) {
        Write-Detail 'skip: Hermes CLI is not installed'
        return $null
    }
    return $config
}

function Assert-HermesConfigPath {
    param([string]$Config)
    $comparer = if ($IsWindows) { [StringComparer]::OrdinalIgnoreCase } else { [StringComparer]::Ordinal }
    $cliConfig = Invoke-HermesConfig @('config', 'path')
    if (-not $comparer.Equals([IO.Path]::GetFullPath($cliConfig.Trim()), $Config)) {
        throw "Hermes config path does not match selected config: $cliConfig (expected $Config)"
    }
}

function Install-HermesSkills {
    $hermesHome = Get-HermesHome
    $config = Get-HermesConfig $hermesHome
    if ($null -eq $config) { return }
    foreach ($name in $script:skillOverrides.Keys) {
        Write-Detail "notice: Hermes reads skills/ directly and will see the tracked $name, not the private version"
    }
    $repoSkills = Resolve-Full $skillsDir
    if ($DryRun) {
        Write-Detail "would append $repoSkills to skills.external_dirs in $config (if not already present)"
        return
    }
    $previousHome = $env:HERMES_HOME
    try {
        # An explicit home also prevents Hermes from selecting a sticky profile.
        $env:HERMES_HOME = $hermesHome
        $comparer = if ($IsWindows) { [StringComparer]::OrdinalIgnoreCase } else { [StringComparer]::Ordinal }
        Assert-HermesConfigPath $config
        $raw = Get-HermesConfigJson 'skills.external_dirs'
        $directories = ConvertFrom-HermesDirectories $raw
        $comparisonPath = Get-HermesComparisonPath $repoSkills $hermesHome
        foreach ($directory in $directories) {
            if ([string]::IsNullOrWhiteSpace($directory)) { continue }
            if ($comparer.Equals((Get-HermesComparisonPath $directory $hermesHome), $comparisonPath)) {
                Write-Detail 'ok: Hermes skills.external_dirs already includes repository skills'
                return
            }
        }
        $desired = @($directories) + @($repoSkills)
        $json = ConvertTo-Json -InputObject $desired -Compress
        Backup-SettingsOnce $config
        $null = Invoke-HermesConfig @('config', 'set', 'skills.external_dirs', $json)
        $actual = Get-HermesConfigJson 'skills.external_dirs'
        $verified = ConvertFrom-HermesDirectories $actual
        if ((ConvertTo-Json -InputObject $verified -Compress) -cne $json) {
            throw 'Hermes skills.external_dirs verification failed after config set'
        }
        Write-Detail "configured: $config (skills.external_dirs)"
    } finally {
        $env:HERMES_HOME = $previousHome
    }
}

# Read a generated personality: two lines, each a key and a JSON string.
function Read-PersonalityFile {
    param([Parameter(Mandatory)][string]$Path)
    $value = [ordered]@{}
    foreach ($line in [IO.File]::ReadAllLines($Path)) {
        if ($line.StartsWith('#')) { continue }
        $index = $line.IndexOf(': ')
        $key = if ($index -gt 0) { $line.Substring(0, $index) } else { '' }
        if ($key -notin 'description', 'system_prompt' -or $value.Contains($key)) {
            throw "${Path}: unexpected line"
        }
        $parsed = ConvertFrom-Json -InputObject $line.Substring($index + 2) -NoEnumerate
        if ($parsed -isnot [string]) { throw "${Path}: $key must be a string" }
        $value[$key] = $parsed
    }
    if ($value.Count -ne 2) { throw "${Path}: needs description and system_prompt" }
    return $value
}

# A personality this installer can own holds exactly description and system_prompt.
function Get-PersonalityDigest {
    param($Value)
    if ($Value -isnot [System.Collections.IDictionary] -or $Value.Count -ne 2 -or
        -not $Value.Contains('description') -or -not $Value.Contains('system_prompt') -or
        $Value['description'] -isnot [string] -or $Value['system_prompt'] -isnot [string]) {
        return $null
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes($Value['description'] + [char]0 + $Value['system_prompt'])
    return 'sha256:' + [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
}

function Test-PersonalityEqual {
    param($Current, $Desired)
    $digest = Get-PersonalityDigest $Current
    return $null -ne $digest -and $digest -ceq (Get-PersonalityDigest $Desired)
}

# Return a Hermes config value that must be a mapping, or an empty one when it is unset.
function Get-HermesConfigMapping {
    param([Parameter(Mandatory)][string]$Key)
    $raw = Get-HermesConfigJson $Key
    $value = if ([string]::IsNullOrWhiteSpace($raw) -or $raw.Trim() -ceq 'null') { @{} } else {
        ConvertFrom-Json -InputObject $raw -AsHashtable -NoEnumerate
    }
    if ($value -isnot [System.Collections.IDictionary]) { throw "Hermes $Key must be a mapping" }
    return , $value
}

function Install-HermesPersonalities {
    $files = @(if (Test-Path -LiteralPath $hermesPersonalitiesDir) {
        Get-ChildItem -LiteralPath $hermesPersonalitiesDir -Filter '*.yaml' | Sort-Object Name
    })
    $hermesHome = Get-HermesHome
    $config = Get-HermesConfig $hermesHome
    if ($null -eq $config) { return }
    if ($files.Count -eq 0) {
        Write-Detail "skip: no generated personalities in $hermesPersonalitiesDir"
        return
    }
    $desired = [ordered]@{}
    foreach ($file in $files) { $desired[$file.BaseName] = Read-PersonalityFile $file.FullName }
    if ($DryRun) {
        foreach ($name in $desired.Keys) {
            Write-Detail "would set personalities.$name in $config if absent or owned by this installer"
        }
        return
    }
    $previousHome = $env:HERMES_HOME
    try {
        $env:HERMES_HOME = $hermesHome
        Assert-HermesConfigPath $config
        $current = Get-HermesConfigMapping 'personalities'
        # Hermes still reads agent.personalities, where earlier installs wrote, and an
        # entry there wins over the top level, so it is the value Hermes uses.
        $legacy = Get-HermesConfigMapping 'agent.personalities'
        $state = Get-InstallState
        $key = [IO.Path]::GetFullPath($config)
        if ($state['hermes_personalities'][$key] -isnot [hashtable]) { $state['hermes_personalities'][$key] = @{} }
        $owned = $state['hermes_personalities'][$key]
        $written = [ordered]@{}
        foreach ($name in $desired.Keys) {
            $value = $desired[$name]
            $digest = Get-PersonalityDigest $value
            $existing = if ($legacy.Contains($name)) { $legacy[$name] } elseif ($current.Contains($name)) { $current[$name] } else { $null }
            $isCurrent = Test-PersonalityEqual $existing $value
            if ($isCurrent -and -not $legacy.Contains($name)) {
                Write-Detail "ok: personality $name is current"
                if ($owned[$name] -cne $digest) { $owned[$name] = $digest; $script:installStateChanged = $true }
                continue
            }
            $recorded = $owned[$name]
            if ($isCurrent) {
                $action = 'moved'
            } elseif ($null -eq $existing) {
                $action = 'added'
            } elseif ($recorded -and (Get-PersonalityDigest $existing) -ceq $recorded) {
                $action = 'updated'
            } elseif ($Force) {
                $action = 'replaced (-Force; the previous value is in the config backup)'
            } else {
                Write-Detail "skip: personality $name exists and was not set by this installer, or was changed since (use -Force to replace)"
                continue
            }
            # A different top-level value gets the same ownership check, so a user's own entry is kept without -Force.
            if ($legacy.Contains($name) -and $current.Contains($name) -and -not (Test-PersonalityEqual $current[$name] $value) `
                    -and -not ($recorded -and (Get-PersonalityDigest $current[$name]) -ceq $recorded)) {
                if (-not $Force) {
                    Write-Detail "skip: personality $name exists and was not set by this installer, or was changed since (use -Force to replace)"
                    continue
                }
                $action = 'replaced (-Force; the previous value is in the config backup)'
            }
            Backup-SettingsOnce $config
            $json = ConvertTo-Json -InputObject $value -Compress
            $null = Invoke-HermesConfig @('config', 'set', "personalities.$name", $json)
            if ($legacy.Contains($name)) {
                $null = Invoke-HermesConfig @('config', 'unset', "agent.personalities.$name")
            }
            $written[$name] = $action
        }
        # Each Hermes call takes seconds, so the writes are read back together.
        if ($written.Count -gt 0) {
            $current = Get-HermesConfigMapping 'personalities'
            $legacy = Get-HermesConfigMapping 'agent.personalities'
        }
        foreach ($name in $written.Keys) {
            $verified = if ($current.Contains($name)) { $current[$name] } else { $null }
            if (-not (Test-PersonalityEqual $verified $desired[$name]) -or $legacy.Contains($name)) {
                throw "Hermes personalities.$name verification failed after config set"
            }
            $owned[$name] = Get-PersonalityDigest $desired[$name]
            $script:installStateChanged = $true
            Write-Detail "$($written[$name]): personality $name"
        }
        foreach ($name in @($owned.Keys | Sort-Object)) {
            if ($desired.Contains($name)) { continue }
            if ($current.Contains($name) -or $legacy.Contains($name)) {
                Write-Detail "note: personality $name was set by this installer, but its role no longer exists; left in place for you to remove"
            } else {
                $owned.Remove($name)
                $script:installStateChanged = $true
            }
        }
    } finally {
        $env:HERMES_HOME = $previousHome
    }
}

# --- paths -----------------------------------------------------------------

$repoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$skillsDir = Join-Path $repoRoot 'skills'
$agentsFile = Join-Path $repoRoot 'AGENTS.md'
$generatedDir = Join-Path $repoRoot 'generated'
$agentsDir = Join-Path $generatedDir 'claude/agents'
$agentSourcesDir = Join-Path $repoRoot 'agent_sources'
$generator = Join-Path $repoRoot '.ci_scripts/generate_agents.py'
$hermesPersonalitiesDir = Join-Path $generatedDir 'hermes/personalities'
$claudeStatuslineSource = Join-Path $repoRoot 'claude\statusline-command.ps1'
$cursorStatuslineSource = Join-Path $repoRoot 'cursor\statusline-command.ps1'

$claudeStatuslineLink = '~/.claude/statusline-command.ps1'
$cursorStatuslineLink = '~/.cursor/statusline-command.ps1'
$claudeSettings = Expand-Home '~/.claude/settings.json'
# Match Cursor CLI precedence; ignore empty/whitespace-only overrides.
$cursorConfigDir = if (-not [string]::IsNullOrWhiteSpace($env:CURSOR_CONFIG_DIR)) {
    $env:CURSOR_CONFIG_DIR
} elseif (-not [string]::IsNullOrWhiteSpace($env:XDG_CONFIG_HOME)) {
    Join-Path $env:XDG_CONFIG_HOME 'cursor'
} else {
    Expand-Home '~/.cursor'
}
$cursorSettings = Join-Path $cursorConfigDir 'cli-config.json'
$codexConfig = Expand-Home '~/.codex/config.toml'

# Status line commands each tool writes into its settings file.
$claudeStatuslineCommand = "pwsh -NoProfile -File `"$(Expand-Home $claudeStatuslineLink)`""
$cursorStatuslineCommand = "pwsh -NoProfile -File `"$(Expand-Home $cursorStatuslineLink)`""

# Per-skill targets: one junction per skill directory.
$perSkillTargets = @(
    '~/.claude/skills'
    '~/.cursor/skills'
    '~/.gemini/config/skills'
    '~/.copilot/skills'
    '~/.codex/skills'
    '~/.grok/skills'
)
# Pi target is conditionally prepended below when -NoPi is not passed.
$script:piPerSkillTarget = '~/.pi/agent/skills'

# Instruction-file targets: one file link to AGENTS.md each.
$instructionTargets = @(
    '~/.claude/AGENTS.md'
    '~/.codex/AGENTS.md'
    '~/.cursor/rules/AGENTS.md'
    '~/.gemini/GEMINI.md'
    '~/.grok/AGENTS.md'
)
# Pi target is conditionally prepended below when -NoPi is not passed.
$script:piInstructionTarget = '~/.pi/agent/AGENTS.md'

# Conditionally prepend Pi targets so the existing loops pick them up.
if (-not $NoPi) {
    $perSkillTargets = @($script:piPerSkillTarget) + $perSkillTargets
    $instructionTargets = @($script:piInstructionTarget) + $instructionTargets
}

# --- run -------------------------------------------------------------------

$script:installState = $null
$script:installStateChanged = $false
$script:canSymlink = $null

Write-Host "Source: $skillsDir"
if ($DryRun) { Write-Host '(dry run: nothing will be changed)' }

# Link each skill into a real directory the tool owns, one directory at a time.
function Install-SkillLinks {
    param([Parameter(Mandatory)][string]$TargetDir)
    $state = Prepare-RealDir $TargetDir $skillsDir
    if ($state -eq 'skip') { return }
    if ($state -eq 'dry-migrate') {
        Write-Detail "would link each skill into $TargetDir"
        return
    }
    foreach ($skill in $skillDirs) {
        if (Test-KeptPrivateLink $skill.Name "$TargetDir/$($skill.Name)") { continue }
        $source = $skill.FullName
        if ($script:skillOverrides.Contains($skill.Name)) { $source = $script:skillOverrides[$skill.Name] }
        if ($DryRun -and -not (Test-Path -LiteralPath $source)) {
            # A dry run builds no merged copy, and Install-DirLink needs an existing source.
            Write-Detail "would link: $(Expand-Home "$TargetDir/$($skill.Name)") -> $source"
            continue
        }
        Install-DirLink $source "$TargetDir/$($skill.Name)" -RelinkInRepo
    }
    Report-StaleSkills $TargetDir
}

# Python runs the external skills helper and the agent generator.
$python = $null
foreach ($candidate in @(
        @{ Name = 'py'; Args = @('-3') }
        @{ Name = 'python3'; Args = @() }
        @{ Name = 'python'; Args = @() })) {
    if (Get-Command $candidate.Name -CommandType Application -ErrorAction SilentlyContinue) {
        # The Windows Store placeholder for python exits non-zero without running anything.
        $global:LASTEXITCODE = 0
        & $candidate.Name @($candidate.Args) -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>$null
        if ($LASTEXITCODE -eq 0) { $python = $candidate; break }
    }
}

# External skills from an untracked external-skills.yaml go into skills/ before
# anything is linked, so every tool sees them; see
# docs/specs/external-skills.md. scripts/external_skills.py plans them,
# and this carries out the plan. Only entries the plan names are removed.
function Invoke-ExternalHelper {
    $global:LASTEXITCODE = 0
    $output = & $python.Name @($python.Args) (Join-Path $repoRoot 'scripts/external_skills.py') --repo $repoRoot @args
    return [pscustomobject]@{ Lines = @($output); Status = $LASTEXITCODE }
}

# Makes one change from the plan and returns whether it succeeded. The helper
# copies and removes copies, without following links inside them.
function Invoke-ExternalAction {
    param([string]$Action, [string]$Name, [string]$Value, [string]$Path)
    switch ($Action) {
        'link' {
            # A symbolic link where allowed, else a junction, which needs no elevation.
            $kind = if ($IsWindows -and -not (Test-SymlinkSupport)) { 'Junction' } else { 'SymbolicLink' }
            New-Item -ItemType $kind -Path $Path -Target $Value | Out-Null
            return $true
        }
        'copy' { return (Invoke-ExternalHelper copy '--' $Name $Value).Status -eq 0 }
        'remove' {
            if ($Value -ne 'link') { return (Invoke-ExternalHelper remove '--' $Name).Status -eq 0 }
            # Remove the reparse point without touching the target contents.
            (Get-Item -LiteralPath $Path -Force).Delete()
            return $true
        }
    }
}

# Carries out one link, copy, or remove action. A failure is a warning, not an
# abort; returns whether skills/<name> is present afterwards, which is what the
# managed block then records.
function Install-ExternalSkill {
    param([string]$Action, [string]$Name, [string]$Value)
    $path = Join-Path $skillsDir $Name
    if ($DryRun) {
        switch ($Action) {
            'link' { Write-Detail "would link: $path -> $Value" }
            'copy' { Write-Detail "would copy: $Value -> $path (renamed)" }
            'remove' { Write-Detail "would remove: $path (no longer configured)" }
        }
        return $Action -ne 'remove'
    }
    try {
        # A removed copy can have left its stray files in the link's place.
        if ($Action -eq 'link' -and (Test-Path -LiteralPath $path -PathType Container) -and
            (Invoke-ExternalHelper make-way '--' $Name).Status -ne 0) {
            throw "$path is in the way"
        }
        $done = Invoke-ExternalAction $Action $Name $Value $path
    } catch {
        Write-Detail "warning: $($_.Exception.Message)"
        $done = $false
    }
    if (-not $done) {
        Write-Detail "warning: could not $Action $path; continuing"
    } else {
        switch ($Action) {
            'link' { Write-Detail "linked: $path -> $Value" }
            'copy' { Write-Detail "copied: $Value -> $path (renamed)" }
            'remove' { Write-Detail "removed: $path (no longer configured)" }
        }
    }
    return $null -ne (Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue)
}

# Names whose tool links point at a private folder or merged copy, and those targets.
$script:skillOverrides = [ordered]@{}
$script:xorcSkillsDir = $null

# Tracked names whose private version has a problem in this run, and whether the
# helper planned private skills at all. Their existing private links are kept.
$script:heldSkills = [System.Collections.Generic.List[string]]::new()
$script:privatePlanned = $false

# Whether a link points at a private version of the skill that this run has no plan for.
function Test-KeptPrivateLink {
    param([string]$Name, [string]$Link)
    if ($script:privatePlanned -and $script:heldSkills -notcontains $Name) { return $false }
    $path = Expand-Home $Link
    if (-not (Test-Path -LiteralPath $path)) { return $false }
    $existing = Get-LinkTarget (Get-Item -LiteralPath $path -Force)
    if (-not $existing) { return $false }
    foreach ($folder in 'private-skills', '.cache/private-skills') {
        if ($existing -ieq [System.IO.Path]::GetFullPath((Join-Path $repoRoot "$folder/$Name"))) {
            Write-Detail "keep: $path -> $existing (the private version could not be checked)"
            return $true
        }
    }
    return $false
}

# Carries out one private-skill line of the plan. A failed build leaves every
# link of the skill as it is, and a failed link is a warning.
function Install-PrivateAction {
    param([string]$Action, [string]$Name, [string]$Value)
    switch ($Action) {
        'override' {
            Write-Detail "override: skills/$Name replaced by private-skills/$Name"
            $script:skillOverrides[$Name] = $Value
        }
        'extend' {
            Write-Detail "extend: skills/$Name extended by private-skills/$Name/SKILL.addendum.md"
            if ($DryRun) {
                Write-Detail "would build: $Value"
            } elseif ((Invoke-ExternalHelper build '--' $Name).Status -ne 0) {
                Write-Detail "warning: could not build $Value; links for $Name stay as they are"
                $script:heldSkills.Add($Name)
                return
            }
            $script:skillOverrides[$Name] = $Value
        }
        'cache-remove' {
            if ($DryRun) {
                Write-Detail "would remove: $Value (no longer extended)"
            } elseif ((Invoke-ExternalHelper remove-cache '--' $Name).Status -eq 0) {
                Write-Detail "removed: $Value (no longer extended)"
            }
        }
        'lib-link' {
            if ($DryRun) {
                Write-Detail "would link: $Name -> $Value"
                return
            }
            try {
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Name) | Out-Null
                # Only a link whose target is gone can be in the way.
                $old = Get-Item -LiteralPath $Name -Force -ErrorAction SilentlyContinue
                if ($old) { $old.Delete() }
                Invoke-ExternalAction 'link' '_lib' $Value $Name | Out-Null
                Write-Detail "linked: $Name -> $Value"
            } catch {
                Write-Detail "warning: could not link ${Name}: $($_.Exception.Message); private skills that use skills/_lib may not run"
            }
        }
        'xorc-dir' { $script:xorcSkillsDir = $Name }
        'xorc-ok' { Write-Detail "ok: $(Join-Path $script:xorcSkillsDir $Name) (already linked)" }
        'xorc-remove' {
            if ($script:heldSkills -contains $Name) { return }
            $path = Join-Path $script:xorcSkillsDir $Name
            if ($DryRun) {
                Write-Detail "would remove: $path"
            } else {
                # Remove the reparse point without touching the target contents.
                (Get-Item -LiteralPath $path -Force).Delete()
                Write-Detail "removed: $path"
            }
        }
        'xorc-link' {
            if ($script:skillOverrides[$Name] -ne $Value) { return }
            $path = Join-Path $script:xorcSkillsDir $Name
            if ($DryRun) {
                Write-Detail "would link: $path -> $Value"
                return
            }
            try {
                New-Item -ItemType Directory -Force -Path $script:xorcSkillsDir | Out-Null
                Invoke-ExternalAction 'link' $Name $Value $path | Out-Null
                Write-Detail "linked: $path -> $Value"
            } catch {
                Write-Detail "warning: could not link ${path}: $($_.Exception.Message); continuing"
            }
        }
    }
}

# Names of skills/ links that other tools manage, which are never linked into a tool.
$script:skippedSkills = [System.Collections.Generic.List[string]]::new()

function Skip-SkillLink {
    param([string]$Name, [string]$Reason)
    [Console]::Error.WriteLine("  warning: skipping skills/${Name}: $Reason")
    $script:skippedSkills.Add($Name)
}

function Install-ExternalSkills {
    Write-Step 'External skills:'
    if ($null -eq $python) {
        Write-Detail 'skip: Python 3.9 or newer not found; install it to install external skills'
        # Only the helper can tell whose a link is, so leave every link alone.
        foreach ($entry in (Get-ChildItem -LiteralPath $skillsDir -Force | Where-Object { $_.LinkType })) {
            Skip-SkillLink $entry.Name 'a link Python is needed to check'
        }
        return
    }
    $planArgs = @('plan')
    if ($NoXorc) { $planArgs += '--no-xorc' }
    $blockArgs = @()
    if ($DryRun) { $blockArgs += '--dry-run' } else { $planArgs += @('--fetch', '--record') }
    $plan = Invoke-ExternalHelper @planArgs
    # 2 is a problem the plan describes; with any other failure there is no plan.
    $script:privatePlanned = $plan.Status -in 0, 2
    $installed = [System.Collections.Generic.List[string]]::new()
    foreach ($line in $plan.Lines) {
        $action, $name, $value = "$line" -split "`t", 3
        switch ($action) {
            'warn' { Write-Detail "warning: $name" }
            'note' { Write-Detail "note: $name" }
            { $_ -in 'error', 'problem' } { Write-Detail "error: $name" }
            'skip' { Skip-SkillLink $name $value }
            'keep' { Write-Detail "ok: $(Join-Path $skillsDir $name) (linked by another tool)" }
            'hold' { $script:heldSkills.Add($name) }
            'unplanned' { $script:privatePlanned = $false }
            'leftover' { $script:leftoverSkills.Add($name) }
            { $_ -in 'override', 'extend', 'cache-remove', 'lib-link' -or $_.StartsWith('xorc-') } {
                Install-PrivateAction $action $name $value
            }

            'ok' {
                Write-Detail "ok: $(Join-Path $skillsDir $name) (already linked)"
                $installed.Add($name)
            }
            { $_ -in 'link', 'copy', 'remove' } {
                if (Install-ExternalSkill $action $name $value) { $installed.Add($name) }
            }
        }
    }
    if ($plan.Status -ne 0) {
        Write-Detail 'skip: external skills were not changed; fix the problems above and rerun'
        $result = Invoke-ExternalHelper refresh-block @blockArgs
    } else {
        $blockArgs += @('--') + @($installed)
        $result = Invoke-ExternalHelper write-block @blockArgs
    }
    $result.Lines | ForEach-Object { Write-Detail $_ }
    if ($result.Status -ne 0) {
        Write-Detail 'warning: could not record external skills in .git/info/exclude; git status may list them'
    }
}

Install-ExternalSkills

Write-Step 'Skill targets:'
$skillDirs = Get-ChildItem -LiteralPath $skillsDir -Directory |
    Where-Object { $script:skippedSkills -notcontains $_.Name } |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'SKILL.md') -PathType Leaf }
foreach ($target in $perSkillTargets) {
    Install-SkillLinks $target
}
# A tool that wrote through a whole-directory link from an older install
# leaves its content in skills/; report it rather than removing it. A directory
# whose name starts with _, such as the shared _lib, is not a skill and is not reported,
# and neither is one with only stray files, such as .DS_Store, which counts as empty.
Get-ChildItem -LiteralPath $skillsDir -Directory |
    Where-Object { -not $_.Name.StartsWith('_') } |
    Where-Object { $script:skippedSkills -notcontains $_.Name } |
    Where-Object { -not (Test-Path -LiteralPath (Join-Path $_.FullName 'SKILL.md') -PathType Leaf) } |
    Where-Object { $script:leftoverSkills -notcontains $_.Name } |
    ForEach-Object { Write-Detail "note: non-skill directory left in place: $($_.Name)" }

# Generate the agents with the same Python code `just ci` runs. generated/
# lives in this clone and is not installed anywhere by itself, so a dry run
# generates too.
Write-Step 'Agent generation:'
$agentsAvailable = $false
$agentsSkip = $null
if (-not (Test-Path -LiteralPath $agentSourcesDir) -or -not (Test-Path -LiteralPath $generator)) {
    $agentsSkip = "no agent sources in $agentSourcesDir"
} elseif ($null -eq $python) {
    $agentsSkip = 'Python 3.9 or newer not found; install it (https://www.python.org/downloads/) to install the agents'
} else {
    $global:LASTEXITCODE = 0
    $output = & $python.Name @($python.Args) $generator --root $repoRoot 2>&1
    foreach ($line in @($output)) { Write-Detail "$line" }
    if ($LASTEXITCODE -ne 0) { throw "Agent generation failed; fix the agent sources and rerun" }
    $agentsAvailable = $true
}
if ($agentsSkip) { Write-Detail "skip: $agentsSkip" }
if ($agentsAvailable -and -not $Copy) {
    $how = if (Test-SymlinkSupport) { 'symbolic links' } else {
        'hard links or copies (symbolic links need Developer Mode or an elevated shell)'
    }
    Write-Detail "agent files are installed as $how"
}

# Generated agents, one file each, into a real directory each tool owns.
$generatedTargets = @(
    @{ Label = 'Claude agents'; Switch = $null; Skip = $false
       Source = $agentsDir; Target = '~/.claude/agents'; Filter = '*.md' }
    @{ Label = 'Codex agents'; Switch = 'NoCodexAgents'; Skip = $NoCodexAgents
       Source = (Join-Path $generatedDir 'codex/agents'); Target = '~/.codex/agents'; Filter = '*.toml' }
    @{ Label = 'Cursor agents'; Switch = 'NoCursorAgents'; Skip = $NoCursorAgents
       Source = (Join-Path $generatedDir 'cursor/agents'); Target = '~/.cursor/agents'; Filter = '*.md' }
)
foreach ($generated in $generatedTargets) {
    Write-Step "$($generated.Label):"
    if ($generated.Skip) {
        Write-Detail "skipped (-$($generated.Switch))."
        continue
    }
    if (-not $agentsAvailable) {
        Write-Detail "skip: $agentsSkip"
        continue
    }
    $files = @(if (Test-Path -LiteralPath $generated.Source) {
        Get-ChildItem -LiteralPath $generated.Source -Filter $generated.Filter | Sort-Object Name
    })
    if ($files.Count -eq 0) {
        Write-Detail "skip: no generated files in $($generated.Source)"
        if (Test-Path -LiteralPath $generated.Source) { Report-ExtraAgents $generated.Source $generated.Target $generated.Filter }
        continue
    }
    $state = Prepare-RealDir $generated.Target $generated.Source
    if ($state -eq 'skip') { continue }
    if ($state -eq 'dry-migrate') {
        Write-Detail "would link each file into $($generated.Target)"
        continue
    }
    foreach ($file in $files) {
        Install-FileLink $file.FullName "$($generated.Target)/$($file.Name)"
    }
    Report-ExtraAgents $generated.Source $generated.Target $generated.Filter
}

Write-Step 'Global instruction file:'
foreach ($target in $instructionTargets) {
    Install-FileLink $agentsFile $target
}

# Xorc discovers ~/.agents only, so a clone elsewhere is linked there; see the
# help text. Its configuration folder is found by the rule of xorc_config_dir in
# scripts/private_skills.py; with a relative XORC_ROOT, Xorc does not start.
$agentsHome = Expand-Home '~/.agents'
$xorcConfigDir = if (-not [string]::IsNullOrEmpty($env:XORC_ROOT)) {
    if ([IO.Path]::IsPathFullyQualified($env:XORC_ROOT)) { Join-Path $env:XORC_ROOT 'config' }
} elseif ($env:XDG_CONFIG_HOME -and [IO.Path]::IsPathFullyQualified($env:XDG_CONFIG_HOME)) {
    Join-Path $env:XDG_CONFIG_HOME 'xorc'
} else {
    Expand-Home '~/.config/xorc'
}
$agentsHomeItem = if (Test-Path -LiteralPath $agentsHome) { Get-Item -LiteralPath $agentsHome -Force } else { $null }
$agentsHomeTarget = if ($agentsHomeItem) { Get-LinkTarget $agentsHomeItem } else { $null }
$cloneAtAgentsHome = $agentsHomeItem -and (
    ((Resolve-Full $agentsHome) -ieq (Resolve-Full $repoRoot)) -or
    ($agentsHomeTarget -and ($agentsHomeTarget -ieq (Resolve-Full $repoRoot))))
Write-Step 'Xorc:'
if ($NoXorc) {
    Write-Detail 'skipped (-NoXorc).'
} elseif (-not $xorcConfigDir) {
    Write-Detail "skip: XORC_ROOT is not an absolute path: $env:XORC_ROOT"
} elseif ($cloneAtAgentsHome) {
    Write-Detail "ok: Xorc reads this clone at $agentsHome directly"
} elseif (-not (Test-Path -LiteralPath $xorcConfigDir -PathType Container)) {
    Write-Detail "skip: Xorc configuration not found at $xorcConfigDir"
} elseif ($agentsHomeItem -and -not $agentsHomeItem.PSIsContainer) {
    Write-Detail "skip: $agentsHome exists and is not a directory"
} else {
    Install-FileLink $agentsFile '~/.agents/AGENTS.md'
    Install-SkillLinks '~/.agents/skills'
    if (Test-Path -LiteralPath $agentSourcesDir -PathType Container) {
        Install-DirLink $agentSourcesDir '~/.agents/agent_sources'
    }
}

if ($NoStatusline) {
    Write-Step 'Status line: skipped (-NoStatusline).'
} else {
    Write-Step 'Status line:'
    Install-FileLink $claudeStatuslineSource $claudeStatuslineLink
    Update-JsonSettings $claudeSettings 'claude' {
        param($s)
        Set-Prop $s 'statusLine' ([pscustomobject]@{ type = 'command'; command = $claudeStatuslineCommand })
    }
    Install-FileLink $cursorStatuslineSource $cursorStatuslineLink
    Update-JsonSettings $cursorSettings 'cursor' -CreateParent {
        param($s)
        Set-Prop $s 'statusLine' ([pscustomobject]@{ type = 'command'; command = $cursorStatuslineCommand })
    }
}

if ($NoAttribution) {
    Write-Step 'Commit attribution: skipped (-NoAttribution).'
} else {
    Write-Step 'Commit attribution:'
    Update-JsonSettings $claudeSettings 'claude' {
        param($s)
        $attr = Get-OrCreateChild $s 'attribution'
        Set-Prop $attr 'commit' ''
        Set-Prop $attr 'pr' ''
        Set-Prop $attr 'sessionUrl' $false
    }
    Update-JsonSettings $cursorSettings 'cursor' {
        param($s)
        $attr = Get-OrCreateChild $s 'attribution'
        Set-Prop $attr 'attributeCommitsToAgent' $false
        Set-Prop $attr 'attributePRsToAgent' $false
    }
    # Codex stores config as TOML; set the top-level key with a line edit.
    if (Test-Path -LiteralPath (Split-Path -Parent $codexConfig)) {
        $desired = 'commit_attribution = ""'
        $text = if (Test-Path -LiteralPath $codexConfig) { Get-Content -LiteralPath $codexConfig -Raw } else { '' }
        if ($text -match '(?m)^\s*commit_attribution\s*=\s*""\s*$') {
            Write-Detail 'ok: codex already disables attribution'
        } elseif ($DryRun) {
            Write-Detail "would set commit_attribution in $codexConfig"
        } else {
            $lines = [System.Collections.Generic.List[string]]($text -split "\r?\n")
            $done = $false
            for ($i = 0; $i -lt $lines.Count; $i++) {
                $stripped = $lines[$i].TrimStart()
                if ($stripped.StartsWith('[')) { $lines.Insert($i, $desired); $done = $true; break }
                if ($stripped -match '^commit_attribution\s*=') { $lines[$i] = $desired; $done = $true; break }
            }
            if (-not $done) { $lines.Add($desired) }
            Backup-SettingsOnce $codexConfig
            Set-Content -LiteralPath $codexConfig -Value (($lines -join "`n").TrimEnd() + "`n") -Encoding UTF8
            Write-Detail "configured: $codexConfig"
        }
    } else {
        Write-Detail 'skip: codex is not installed'
    }
    Write-Detail 'note: gemini and grok document no attribution setting; nothing to change'
}

if ($NoHermes) {
    Write-Step 'Hermes skills: skipped (-NoHermes).'
    Write-Step 'Hermes personalities: skipped (-NoHermes).'
} else {
    Write-Step 'Hermes skills:'
    Install-HermesSkills
    if ($NoHermesPersonalities) {
        Write-Step 'Hermes personalities: skipped (-NoHermesPersonalities).'
    } elseif (-not $agentsAvailable) {
        Write-Step 'Hermes personalities:'
        Write-Detail "skip: $agentsSkip"
    } else {
        Write-Step 'Hermes personalities:'
        Install-HermesPersonalities
    }
}

Save-InstallState

if ($DryRun) {
    Write-Host 'Dry run: nothing was changed.'
} else {
    Write-Host 'Done.'
}
