# Workbook registry for update_forecasts.ps1.
#
# The launcher looks only at the top level of outputs/. It recognises each workbook from the sheet names in the
# package's xl/workbook.xml, which it reads without Excel and without locking the file. The first layout that
# matches wins. A future product adds one entry to $launcherLayouts. The launcher never writes to excel/: the
# published Demo workbooks there are rebuilt only by the build scripts.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', 'launcherEnsembleOperations',
    Justification='Read by update_forecasts.ps1, which dot-sources this file.')]
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidGlobalVars', '',
    Justification='The sync scripts run in this process and record here the Excel sessions they had to stop.')]
param()

Add-Type -AssemblyName System.IO.Compression

$launcherArchivedV3 = 'archived v3/v3.1 workflow; refresh in Excel with Data > Refresh All'
$launcherLayouts = @(
    [pscustomobject]@{ Name = 'Q1 Points Estimator'; Product = 'q1'; Rank = 1; Ensemble = $false
        All = @('Q1 Sources', 'Q1 Control Panel'); None = @('V32 Sources'); Sync = 'sync_excel_q1.ps1'; Skip = $null }
    [pscustomobject]@{ Name = 'v4.2 layout'; Product = $null; Rank = 0; Ensemble = $false
        All = @('V41 Sources', 'Q1 Sources'); None = @(); Sync = $null
        Skip = 'v4.2 layout with Q1 sheets; rebuild with build_excel_v41.ps1 and build_excel_q1.ps1' }
    [pscustomobject]@{ Name = 'V41'; Product = 'full-game'; Rank = 3; Ensemble = $true
        All = @('V41 Sources'); None = @(); Sync = 'sync_excel_v32.ps1'; Skip = $null }
    [pscustomobject]@{ Name = 'V40'; Product = 'full-game'; Rank = 2; Ensemble = $true
        All = @('V40 Sources'); None = @(); Sync = 'sync_excel_v32.ps1'; Skip = $null }
    [pscustomobject]@{ Name = 'v3.2'; Product = 'full-game'; Rank = 1; Ensemble = $false
        All = @('V32 Sources'); None = @(); Sync = 'sync_excel_v32.ps1'; Skip = $null }
    [pscustomobject]@{ Name = 'v3.0/v3.1'; Product = $null; Rank = 0; Ensemble = $false
        All = @('Forecast Sources'); None = @(); Sync = $null; Skip = $launcherArchivedV3 }
    [pscustomobject]@{ Name = 'v3.0/v3.1'; Product = $null; Rank = 0; Ensemble = $false
        All = @('Game Inputs', 'Calculation'); None = @(); Sync = $null; Skip = $launcherArchivedV3 }
)
# Archived copies keep a recognised layout, so they are skipped by name.
$launcherArchivedNames = @('*_before_*', '*_with_Q1_v42*')
$launcherConfigName = 'launcher_workbooks.json'
# Refresh scope per operation. Every other operation refreshes the primary full-game workbook only.
$launcherAllOperations = @('daily', 'manual', 'force', 'full', 'rebuild', 'resolve')
$launcherQ1Operations = @('q1', 'fit-q1', 'train-q1', 'evaluate-q1', 'model-q1')
$launcherNoOperations = @('key')
# These operations need the v4 ensemble workflow, so a v3.2 workbook is never their primary workbook.
$launcherEnsembleOperations = @('train-ensemble', 'evaluate-ensemble', 'market') + $launcherQ1Operations

function Get-LauncherInputSource([string]$DataDirectory) {
    # data\inputs\input_source.json chooses where inputs come from: the workbooks (also when the file is missing) or
    # the local app. An unreadable file stops the launcher rather than falling back silently.
    $path = Join-Path $DataDirectory 'inputs\input_source.json'
    if (!(Test-Path -LiteralPath $path -PathType Leaf)) { return 'workbook' }
    $message = "$path is not valid. Switch the input source again on the app's Data status page."
    try {
        $record = [IO.File]::ReadAllText($path) | ConvertFrom-Json
    } catch {
        throw $message
    }
    if ($record -isnot [Management.Automation.PSCustomObject] -or $record.format -ne 1 -or
        [string]$record.input_source -cnotin @('workbook', 'app')) {
        throw $message
    }
    [string]$record.input_source
}

function Get-LauncherAppNotice([string]$DataDirectory) {
    'Input source: app (' + (Join-Path $DataDirectory 'inputs') + '). Workbook input sheets were not read.'
}

function Get-LauncherScope([string]$Operation, [bool]$SkipSync) {
    if ($SkipSync -or $Operation -in $launcherNoOperations) { return 'none' }
    if ($Operation -in $launcherAllOperations) { return 'all' }
    if ($Operation -in $launcherQ1Operations) { return 'q1' }
    'full-game'
}

function Get-LauncherScopeText([string]$Scope) {
    switch ($Scope) {
        'all' { 'every enabled workbook, input workbooks first' }
        'q1' { 'the Q1 workbook only' }
        'full-game' { 'the primary full-game workbook only' }
        default { 'no workbook' }
    }
}

function Get-LauncherSheets([string]$Path) {
    # Read only xl/workbook.xml, sharing the file with Excel and any other reader or writer.
    try {
        $stream = [IO.File]::Open($Path, 'Open', 'Read', ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
        try {
            $zip = New-Object IO.Compression.ZipArchive($stream, [IO.Compression.ZipArchiveMode]::Read)
            try {
                $entry = $zip.GetEntry('xl/workbook.xml')
                if (!$entry) { return $null }
                $reader = New-Object IO.StreamReader($entry.Open())
                try { $xml = [xml]$reader.ReadToEnd() } finally { $reader.Dispose() }
                $names = @($xml.workbook.sheets.sheet | ForEach-Object { [string]$_.name })
                return , $names
            } finally { $zip.Dispose() }
        } finally { $stream.Dispose() }
    } catch {
        return $null
    }
}

function Get-LauncherLayout([string[]]$Sheets) {
    foreach ($layout in $launcherLayouts) {
        if (@($layout.All | Where-Object { $_ -notin $Sheets }).Count -eq 0 -and
            @($layout.None | Where-Object { $_ -in $Sheets }).Count -eq 0) {
            return $layout
        }
    }
    $null
}

function Stop-LauncherConfig([string]$Message) {
    throw "$launcherConfigName is not valid: $Message. See launcher_workbooks.example.json for the format."
}

function Read-LauncherConfig([string]$Path) {
    # Returns lower-case file name -> File, Enabled. No config file means every recognised workbook is enabled.
    $result = @{}
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { return $result }
    try {
        $config = [IO.File]::ReadAllText($Path) | ConvertFrom-Json
    } catch {
        Stop-LauncherConfig 'it is not JSON'
    }
    if ($config -isnot [Management.Automation.PSCustomObject]) { Stop-LauncherConfig 'expected an object with "workbooks"' }
    $keys = @($config.PSObject.Properties.Name)
    if ($keys.Count -ne 1 -or $keys[0] -cne 'workbooks') { Stop-LauncherConfig 'the only top-level key is "workbooks"' }
    if ($config.workbooks -isnot [array]) { Stop-LauncherConfig '"workbooks" must be a list' }
    foreach ($item in $config.workbooks) {
        if ($item -isnot [Management.Automation.PSCustomObject]) { Stop-LauncherConfig 'each workbook is an object' }
        $names = @($item.PSObject.Properties.Name)
        $unknown = @($names | Where-Object { $_ -cnotin @('file', 'enabled') })
        if ($unknown.Count) { Stop-LauncherConfig ('unknown key "' + $unknown[0] + '"') }
        if ('file' -cnotin $names -or 'enabled' -cnotin $names) { Stop-LauncherConfig 'each workbook needs "file" and "enabled"' }
        $file = $item.file
        if ($file -isnot [string] -or $file -notmatch '^[^\\/:*?"<>|]+\.xlsx$' -or $file.StartsWith('~$')) {
            Stop-LauncherConfig ('"' + $file + '" must be a bare .xlsx file name in outputs, without a folder')
        }
        if ($item.enabled -isnot [bool]) { Stop-LauncherConfig ('"enabled" for ' + $file + ' must be true or false') }
        if ($result.ContainsKey($file.ToLowerInvariant())) { Stop-LauncherConfig ($file + ' is listed twice') }
        $result[$file.ToLowerInvariant()] = [pscustomobject]@{ File = $file; Enabled = $item.enabled }
    }
    $result
}

function New-LauncherEntry([string]$Path, [hashtable]$Config, [bool]$Explicit) {
    $file = [IO.Path]::GetFileName($Path)
    $sheets = Get-LauncherSheets $Path
    $layout = if ($null -ne $sheets) { Get-LauncherLayout $sheets } else { $null }
    $reasons = New-Object Collections.Generic.List[string]
    if (!$Explicit) {
        foreach ($pattern in $launcherArchivedNames) {
            if ($file -like $pattern) { $reasons.Add("archived copy by name ($pattern)") }
        }
    }
    if ($null -eq $sheets) { $reasons.Add('not a readable workbook package') }
    elseif (!$layout) { $reasons.Add('not a recognised workbook') }
    elseif ($layout.Skip) { $reasons.Add($layout.Skip) }
    if (!$Explicit -and $Config.ContainsKey($file.ToLowerInvariant()) -and !$Config[$file.ToLowerInvariant()].Enabled) {
        $reasons.Add("disabled in $launcherConfigName")
    }
    [pscustomobject]@{
        File = $file; Path = $Path; Layout = if ($layout) { $layout.Name } else { '-' }
        Product = if ($layout -and !$layout.Skip) { $layout.Product } else { $null }
        Rank = if ($layout) { $layout.Rank } else { 0 }; Ensemble = [bool]($layout -and $layout.Ensemble)
        Sync = if ($layout) { $layout.Sync } else { $null }
        Status = if ($reasons.Count) { 'Skipped' } else { 'Candidate' }; Reason = $reasons -join '; '
        Role = $null; Seconds = $null
    }
}

function Resolve-LauncherBook([string]$Path, [string]$Outputs, [string]$Product, [string]$Parameter) {
    $full = [IO.Path]::GetFullPath($Path)
    if (!$full.StartsWith($Outputs.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "$Parameter must be a workbook under outputs. The launcher never refreshes the published workbooks in excel."
    }
    if (!(Test-Path -LiteralPath $full -PathType Leaf)) { throw "$Parameter does not exist: $full" }
    $entry = New-LauncherEntry $full @{} $true
    if ($entry.Status -ne 'Candidate') { throw "$Parameter cannot be refreshed: $($entry.File): $($entry.Reason)." }
    if ($entry.Product -ne $Product) {
        $expected = if ($Product -eq 'q1') { 'a Q1 Points Estimator workbook' } else { 'a full-game workbook (V41, V40 or v3.2)' }
        throw "$Parameter must be $expected; $($entry.File) has the $($entry.Layout) layout."
    }
    $entry
}

function Select-LauncherBook($Entries, [string]$Product, [bool]$EnsembleOnly, [string]$Parameter) {
    $candidates = @($Entries | Where-Object {
            $_.Status -eq 'Candidate' -and $_.Product -eq $Product -and (!$EnsembleOnly -or $_.Ensemble)
        })
    if (!$candidates.Count) { return $null }
    $top = ($candidates | Measure-Object -Property Rank -Maximum).Maximum
    $best = @($candidates | Where-Object { $_.Rank -eq $top })
    if ($best.Count -gt 1) {
        throw ("Two enabled $($best[0].Layout) workbooks: $($best[0].File) and $($best[1].File). " +
            "Disable one in $launcherConfigName or pass $Parameter.")
    }
    $best[0]
}

function Get-LauncherPlan {
    param([string]$Root, [bool]$Discover, [string]$WorkbookPath, [string]$Q1WorkbookPath, [bool]$EnsembleOnly)
    $outputs = Join-Path $Root 'outputs'
    $entries = New-Object Collections.ArrayList
    if ($Discover) {
        $config = Read-LauncherConfig (Join-Path $Root $launcherConfigName)
        $seen = @{}
        if (Test-Path -LiteralPath $outputs -PathType Container) {
            foreach ($item in Get-ChildItem -LiteralPath $outputs -Force | Sort-Object Name) {
                $seen[$item.Name.ToLowerInvariant()] = $true
                $skip = if ($item.PSIsContainer) { 'subfolder; never scanned' }
                elseif ($item.Name.StartsWith('~$')) { 'Excel lock file' }
                elseif ($item.Extension -ine '.xlsx') { 'not an .xlsx workbook' }
                if ($skip) {
                    $name = if ($item.PSIsContainer) { $item.Name + '\' } else { $item.Name }
                    [void]$entries.Add([pscustomobject]@{ File = $name; Path = $item.FullName; Layout = '-'; Product = $null
                            Rank = 0; Ensemble = $false; Sync = $null; Status = 'Skipped'; Reason = $skip; Role = $null; Seconds = $null })
                } else {
                    [void]$entries.Add((New-LauncherEntry $item.FullName $config $false))
                }
            }
        }
        foreach ($key in $config.Keys | Sort-Object) {
            if (!$seen.ContainsKey($key)) {
                $file = $config[$key].File
                [void]$entries.Add([pscustomobject]@{ File = $file; Path = (Join-Path $outputs $file); Layout = '-'; Product = $null
                        Rank = 0; Ensemble = $false; Sync = $null; Status = 'Skipped'
                        Reason = "listed in $launcherConfigName but missing"; Role = $null; Seconds = $null })
            }
        }
    }
    $books = @{}
    foreach ($request in @(@('primary', $WorkbookPath, 'full-game', '-WorkbookPath'), @('q1', $Q1WorkbookPath, 'q1', '-Q1WorkbookPath'))) {
        $role, $path, $product, $parameter = $request
        if ($path) {
            $book = Resolve-LauncherBook $path $outputs $product $parameter
            $existing = @($entries | Where-Object { $_.Path -ieq $book.Path })
            foreach ($item in $existing) { $entries.Remove($item) }
            [void]$entries.Add($book)
        } elseif ($Discover) {
            $book = Select-LauncherBook $entries $product ($EnsembleOnly -and $product -eq 'full-game') $parameter
        } else {
            $book = $null
        }
        if ($book) { $book.Role = $role }
        $books[$role] = $book
    }
    # AppMode: inputs come from the app, so every workbook, the primary and Q1 ones too, is a view-only refresh.
    [pscustomobject]@{ Entries = $entries; Primary = $books['primary']; Q1 = $books['q1']; AppMode = $false }
}

function Get-LauncherRefreshList($Plan, [string]$Scope) {
    switch ($Scope) {
        'all' {
            @($Plan.Primary, $Plan.Q1 | Where-Object { $_ }) +
            @($Plan.Entries | Where-Object { $_.Status -eq 'Candidate' -and !$_.Role } | Sort-Object File)
        }
        'q1' { @($Plan.Q1 | Where-Object { $_ }) }
        'full-game' { @($Plan.Primary | Where-Object { $_ }) }
        default { @() }
    }
}

function Test-LauncherWorkbookOpen([string]$Path) {
    $lock = Join-Path (Split-Path -Parent $Path) ('~$' + [IO.Path]::GetFileName($Path))
    if ([IO.File]::Exists($lock)) { return $true }
    try {
        ([IO.File]::Open($Path, 'Open', 'Read', 'Read')).Dispose()
        $false
    } catch [IO.IOException] {
        $true
    }
}

function Format-LauncherLine([string]$Status, $Entry, [string]$Detail) {
    $layout = if ($Entry.Layout -and $Entry.Layout -ne '-') { "[$($Entry.Layout)]" } else { '' }
    $seconds = if ($null -ne $Entry.Seconds) { ' {0:0.0} s' -f $Entry.Seconds } else { '' }
    '  {0,-13} {1}  {2}  {3}{4}' -f $Status, $Entry.File, $layout, $Detail, $seconds
}

function Get-LauncherRoleText($Entry, $AppMode = $false) {
    # A plan without AppMode (built before app mode existed) is workbook mode.
    if ([bool]$AppMode) { return ' (view-only refresh)' }
    switch ($Entry.Role) {
        'primary' { ' (primary input workbook)' }
        'q1' { ' (Q1 input workbook)' }
        default { ' (view-only refresh)' }
    }
}

function Write-LauncherPlan($Plan, [string]$Operation, [string]$Scope, [bool]$Ensemble) {
    Write-Host "Workbook plan for $Operation. Refresh scope: $(Get-LauncherScopeText $Scope)."
    $primary = if ($Plan.Primary) { "$($Plan.Primary.File) [$($Plan.Primary.Layout)]" } else { 'none' }
    $q1 = if ($Plan.Q1) { "$($Plan.Q1.File) [$($Plan.Q1.Layout)]" } else { 'none' }
    $mode = if ($Ensemble) { 'ensemble (v4)' } else { 'v3.2' }
    Write-Host "Primary full-game workbook: $primary. Mode: $mode."
    Write-Host "Q1 workbook: $q1."
    $refresh = @(Get-LauncherRefreshList $Plan $Scope)
    foreach ($entry in $refresh) {
        Write-Host (Format-LauncherLine 'Will refresh' $entry ($entry.Sync + (Get-LauncherRoleText $entry $Plan.AppMode)))
    }
    foreach ($entry in $Plan.Entries | Where-Object { $_ -notin $refresh }) {
        $detail = if ($entry.Status -eq 'Skipped') { $entry.Reason } else { "$($entry.Sync); not in the refresh scope of $Operation" }
        Write-Host (Format-LauncherLine 'Skipped' $entry $detail)
    }
}

function Invoke-LauncherRefresh($Plan, [string]$Operation, [string]$Root, [string]$Exports) {
    # Refresh each workbook in scope; one failure does not stop the others. Returns the failed entries.
    $scope = Get-LauncherScope $Operation $false
    $refresh = @(Get-LauncherRefreshList $Plan $scope)
    $failed = New-Object Collections.ArrayList
    $lines = New-Object Collections.Generic.List[string]
    foreach ($entry in $refresh) {
        if ((!$entry.Role -or $Plan.AppMode) -and (Test-LauncherWorkbookOpen $entry.Path)) {
            $lines.Add((Format-LauncherLine 'Skipped' $entry 'open in Excel; close it and run Daily Update again'))
            continue
        }
        $timer = [Diagnostics.Stopwatch]::StartNew()
        # Excel sessions that the sync had to stop because they did not exit (excel_session.ps1).
        $global:NbaExcelStoppedSessions = New-Object Collections.ArrayList
        try {
            $receipt = @(& (Join-Path $Root ('excel\' + $entry.Sync)) -WorkbookPath $entry.Path -ExportsPath $Exports)
            $entry.Seconds = $timer.Elapsed.TotalSeconds
            $detail = $entry.Sync + (Get-LauncherRoleText $entry $Plan.AppMode)
            # A sync that adds the robust pricing layout keeps the previous workbook under backups.
            $kept = @($receipt | Where-Object { $_ -and $_.PSObject.Properties['Backup'] -and $_.Backup })
            if ($kept) { $detail += '; robust pricing layout added, previous copy kept as ' + $kept[0].Backup }
            $lines.Add((Format-LauncherLine 'Refreshed' $entry $detail))
        } catch {
            $entry.Seconds = $timer.Elapsed.TotalSeconds
            [void]$failed.Add($entry)
            $lines.Add((Format-LauncherLine 'Failed' $entry ($entry.Sync + ': ' + $_.Exception.Message)))
        }
        $book = [pscustomobject]@{File=$entry.File; Layout=$entry.Layout; Seconds=$null}
        foreach ($stop in $global:NbaExcelStoppedSessions) {
            $lines.Add((Format-LauncherLine 'Excel stopped' $book ('step ' + $stop.Step + ': Excel process ' + $stop.Pid +
                ' did not exit after Quit; the sync stopped it. Other Excel processes were not touched.')))
        }
    }
    $global:NbaExcelStoppedSessions = $null
    foreach ($entry in $Plan.Entries | Where-Object { $_ -notin $refresh }) {
        $detail = if ($entry.Status -eq 'Skipped') { $entry.Reason } else { "not in the refresh scope of $Operation" }
        $lines.Add((Format-LauncherLine 'Skipped' $entry $detail))
    }
    Write-Host "Workbooks after $Operation ($(Get-LauncherScopeText $scope)):"
    foreach ($line in $lines) { Write-Host $line }
    $failed
}
