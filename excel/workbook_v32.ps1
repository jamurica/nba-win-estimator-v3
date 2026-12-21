[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseDeclaredVarsMoreThanAssignments', 'v32Red',
    Justification='Shared colour, read by the view scripts that dot-source this file.')]
param()

. (Join-Path $PSScriptRoot 'excel_session.ps1')

$v32Navy = 0x39251B
$v32Teal = 0x73650B
$v32Pale = 0xF5EFE8
$v32Input = 0xDAF3E2
$v32Red = 0xDDDDF8

function Get-V32Path([string]$Path) {
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Get-V32Literal([string]$Path) {
    return $Path.Replace('#', '#(0023)').Replace('"', '""')
}

function Assert-V32PrivateWorkbook([string]$Path) {
    $workspace = Split-Path -Parent $PSScriptRoot
    $roots = @(Join-Path $workspace 'outputs')
    $parent = Split-Path -Parent $workspace
    if ((Split-Path -Leaf $parent) -eq '.cache') {
        $roots += Join-Path (Split-Path -Parent $parent) 'outputs'
    }
    foreach ($root in $roots) {
        if (!$Path.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { continue }
        $folder = $Path
        while ($folder.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
            if ((Test-Path -LiteralPath $folder) -and
                ([IO.File]::GetAttributes($folder) -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Private workbooks must use ordinary files and directories under outputs.'
            }
            $folder = Split-Path -Parent $folder
        }
        return
    }
    throw 'Private workbooks must be under the ignored outputs directory.'
}

function New-V32Stage([string]$Workbook) {
    $folder = Join-Path (Split-Path -Parent $Workbook) ('.excel-v32-' + [guid]::NewGuid().ToString('N'))
    $null = [IO.Directory]::CreateDirectory($folder)
    return Join-Path $folder ([IO.Path]::GetFileName($Workbook))
}

function Invoke-V32Native([string]$Path, [scriptblock]$Action) {
    $caller = [IO.Path]::GetFileName([string](Get-PSCallStack)[1].ScriptName)
    $label = ('{0} {1}' -f $(if ($caller) { $caller } else { 'command' }), [IO.Path]::GetFileName($Path))
    $existing = @(Get-Process -Name EXCEL -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $started = [datetime]::UtcNow
    $excel = $null
    $book = $null
    $guard = $null
    $process = $null
    $owned = $false
    $failure = $null
    $cleanupError = $null
    $result = @()
    try {
        $excel = New-Object -ComObject Excel.Application
        $candidate = Get-ExcelSessionProcess $excel
        $owned = ($existing -notcontains $candidate.Id) -and $candidate.ProcessName -ieq 'EXCEL' -and
            $candidate.StartTime.ToUniversalTime().AddSeconds(2) -ge $started -and
            $candidate.SessionId -eq (Get-Process -Id $PID).SessionId
        if ($owned) {
            $process = $candidate
            Register-ExcelSession $process $label
        }
        if (!$owned -or $excel.Workbooks.Count -ne 0) { throw 'An isolated Excel process is required.' }
        $excel.Visible = $false
        $excel.DisplayAlerts = $false
        $excel.AskToUpdateLinks = $false
        $excel.EnableEvents = $false
        $excel.AutomationSecurity = 3
        $excel.ScreenUpdating = $false
        $guard = $excel.Workbooks.Add(-4167)
        $excel.Calculation = -4135
        $book = $excel.Workbooks.Open($Path, 0, $false)
        $guard.Close($false)
        $guard = $null
        if ($book.ReadOnly) { throw 'Excel opened the staged workbook read-only.' }
        # The output is written after the session has ended; see excel_session.ps1.
        $result = @(& $Action $book $excel)
        $excel.Calculation = -4105
        $excel.Calculate()
        $book.Save()
    }
    catch {
        $failure = $_
        throw
    }
    finally {
        # The objects that the action no longer references must be released before the workbooks close; see
        # excel_session.ps1. Every step below runs even when an earlier one fails.
        Clear-ExcelComReferences
        foreach ($workbook in @($book, $guard)) {
            if ($null -eq $workbook) { continue }
            try { $workbook.Close($false) } catch { if ($null -eq $cleanupError) { $cleanupError = $_ } }
            try { $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($workbook) } catch { }
        }
        $workbook = $null
        $book = $null
        $guard = $null
        if ($null -ne $excel) {
            if ($owned) {
                try { $excel.Quit() } catch { if ($null -eq $cleanupError) { $cleanupError = $_ } }
            }
            try { $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel) } catch { }
            $excel = $null
        }
        Clear-ExcelComReferences
        Close-ExcelSession $process $label
    }
    # A failed close or quit is reported unless the action's own error is already on its way.
    if ($null -ne $cleanupError -and $null -eq $failure) { throw $cleanupError }
    $result
}

function Set-V32Values($Range, [object[]]$Values, [switch]$Across) {
    for ($index = 0; $index -lt $Values.Count; $index++) {
        if ($Across) { $Range.Cells.Item(1,($index+1)).Value2 = $Values[$index] }
        else { $Range.Cells.Item(($index+1),1).Value2 = $Values[$index] }
    }
}

function Set-V32Banner($Sheet, [string]$Title, [string]$Subtitle, [string]$Last) {
    $Sheet.Range("A1:${Last}45").Font.Name = 'Aptos'
    $Sheet.Range("A1:${Last}45").Font.Color = $v32Navy
    $Sheet.Range("A1:${Last}45").VerticalAlignment = -4108
    $heading = $Sheet.Range("A1:${Last}1")
    $heading.Merge()
    $heading.RowHeight = 42
    $heading.Interior.Color = $v32Navy
    $heading.Font.Color = 0xFFFFFF
    $heading.Font.Bold = $true
    $heading.Font.Size = 24
    $Sheet.Range('A1').Value2 = '  ' + $Title
    $note = $Sheet.Range("A2:${Last}2")
    $note.Merge()
    $note.WrapText = $true
    $note.RowHeight = 33
    $note.Interior.Color = $v32Pale
    $Sheet.Range('A2').Value2 = '  ' + $Subtitle
    $Sheet.Tab.Color = $v32Teal
}

function Set-V32Band($Range, [string]$Title) {
    $Range.Merge()
    $Range.Interior.Color = $v32Teal
    $Range.Font.Color = 0xFFFFFF
    $Range.Font.Bold = $true
    $Range.RowHeight = 22
    $Range.Cells.Item(1,1).Value2 = '  ' + $Title
}

function Set-V32Header($Range) {
    $Range.Interior.Color = $v32Teal
    $Range.Font.Color = 0xFFFFFF
    $Range.Font.Bold = $true
    $Range.RowHeight = 30
    $Range.WrapText = $true
}

function Set-V32Window($Excel, $Sheet, [int]$Rows, [int]$Columns = 0) {
    $null = $Sheet.Activate()
    $Excel.ActiveWindow.DisplayGridlines = $false
    $Excel.ActiveWindow.FreezePanes = $false
    $Excel.ActiveWindow.SplitRow = $Rows
    $Excel.ActiveWindow.SplitColumn = $Columns
    if ($Rows -or $Columns) { $Excel.ActiveWindow.FreezePanes = $true }
    $null = $Sheet.Range('A1').Select()
}

function Add-V32List($Range, [string]$Formula, [string]$Prompt) {
    $Range.Validation.Delete()
    $Range.Validation.Add(3, 1, 1, $Formula)
    $Range.Validation.InCellDropdown = $true
    $Range.Validation.IgnoreBlank = $true
    $Range.Validation.ShowError = $true
    $Range.Validation.ShowInput = $true
    $Range.Validation.InputMessage = $Prompt
    $Range.Validation.ErrorMessage = 'Select one of the listed options.'
}

function Add-V32Integer($Range, [int]$Minimum, [int]$Maximum) {
    $Range.Validation.Add(1, 1, 1, $Minimum, $Maximum)
    $Range.Validation.IgnoreBlank = $true
    $Range.Validation.ShowError = $true
    $Range.Validation.ErrorMessage = ('Enter a whole number from {0} to {1}.' -f $Minimum, $Maximum)
}

function Add-V32Rule($Range, [string]$Formula, [int]$Color) {
    $rule = $Range.FormatConditions.Add(2, [Type]::Missing, $Formula)
    $rule.Interior.Color = $Color
}

function Read-V32Csv([string]$Path, [string[]]$Required) {
    $header = Get-Content -LiteralPath $Path -Encoding UTF8 -TotalCount 1
    $names = @($header -split ',' | ForEach-Object { $_.Trim('"') })
    foreach ($column in $Required) {
        if ($names -cnotcontains $column) { throw ('Missing CSV column "{0}" in {1}.' -f $column, (Split-Path -Leaf $Path)) }
    }
    return Import-Csv -LiteralPath $Path -Encoding UTF8
}

function Get-V32FixtureIndex([object[]]$Rows) {
    $byKey = @{}
    foreach ($record in $Rows) {
        $key = [string]$record.fixture_key
        if ($key -cnotmatch '^[a-f0-9]{64}$' -or $byKey.ContainsKey($key)) {
            throw 'The results export contains an invalid or duplicate fixture key.'
        }
        $byKey[$key] = $record
    }
    return $byKey
}

function Get-V32ResultStatus($Record) {
    $status = [string]$Record.result_status
    if (!$status) { return 'Awaiting final result' }
    return $status.Replace('_', ' ')
}

function Update-V32Results($Book, [string]$ExportsPath) {
    $columns = @('fixture_id','game_date','home_team_id','away_team_id','tipoff_utc','fixture_key',
        'result_status','can_report','conflict_id')
    $queue = @(Read-V32Csv (Join-Path $ExportsPath 'results_queue.csv') $columns)
    $byKey = Get-V32FixtureIndex $queue
    $manualIssues = @(Read-V32Csv (Join-Path $ExportsPath 'manual_result_issues.csv') @('fixture_key','message'))
    $issuesByKey = @{}
    foreach ($issue in $manualIssues) {
        if ($issue.fixture_key) { $issuesByKey[$issue.fixture_key] = $issue.message }
    }
    $sheet = $Book.Worksheets.Item('Results Input')
    $table = $sheet.ListObjects.Item('V32ResultsInput')
    $expected = @('Fixture ID','NBA Date','Home','Away','Tipoff UTC','Home Score','Away Score','Status','Conflict ID','Fixture Key')
    if ($table.ListColumns.Count -ne $expected.Count) { throw 'Results Input has an unexpected table layout.' }
    for ($i = 0; $i -lt $expected.Count; $i++) {
        if ($table.ListColumns.Item($i+1).Name -cne $expected[$i]) { throw 'Results Input headers have changed.' }
    }
    $sheet.Unprotect()
    $seen = @{}
    $blankRow = $null
    for ($index = 1; $index -le $table.ListRows.Count; $index++) {
        $row = $table.ListRows.Item($index).Range
        $values = $row.Value2
        $key = [string]$values[1,10]
        if (!$key) {
            if (-not ($values[1,1] -or $values[1,6] -or $values[1,7])) { $blankRow = $row }
            else { $row.Cells.Item(1,8).Value2 = 'Invalid fixture identity' }
            continue
        }
        $record = $byKey[$key]
        $seen[$key] = $true
        if ($null -eq $record) {
            $status = 'Fixture changed or absent from the latest export'
            $conflict = ''
        }
        else {
            $identity = @($record.fixture_id,$record.game_date,$record.home_team_id,$record.away_team_id,$record.tipoff_utc)
            $matches = $true
            for ($i = 0; $i -lt $identity.Count; $i++) {
                if ([string]$values[1,($i+1)] -cne [string]$identity[$i]) { $matches = $false }
            }
            $status = if (!$matches) { 'Fixture identity differs from the export' } elseif ($issuesByKey.ContainsKey($key)) {
                $issuesByKey[$key]
            } else { Get-V32ResultStatus $record }
            $conflict = [string]$record.conflict_id
        }
        $row.Cells.Item(1,8).Value2 = $status
        $row.Cells.Item(1,9).Value2 = $conflict
    }
    $added = 0
    foreach ($record in $queue) {
        $key = [string]$record.fixture_key
        if ($seen.ContainsKey($key) -or ($record.can_report -notin @('true','1') -and !$record.conflict_id)) { continue }
        if ($null -eq $blankRow) { $row = $table.ListRows.Add().Range }
        else { $row = $blankRow; $blankRow = $null }
        $row.NumberFormat = '@'
        $row.Cells.Item(1,6).Resize(1,2).NumberFormat = '0'
        $row.Cells.Item(1,6).Resize(1,2).Locked = $false
        $row.Cells.Item(1,6).Resize(1,2).Interior.Color = $v32Input
        $row.Cells.Item(1,8).WrapText = $true
        $status = if ($issuesByKey.ContainsKey($key)) { $issuesByKey[$key] } else { Get-V32ResultStatus $record }
        Set-V32Values ($row.Cells.Item(1,1)) @($record.fixture_id,$record.game_date,$record.home_team_id,
            $record.away_team_id,$record.tipoff_utc,'','',$status,[string]$record.conflict_id,$key) -Across
        $row.RowHeight = 34
        $added++
    }
    $inputs = $table.DataBodyRange.Cells.Item(1,6).Resize($table.ListRows.Count,2)
    $inputs.Validation.Delete()
    Add-V32Integer $inputs 1 250
    $sheet.Range('A3').Value2 = if (!$table.DataBodyRange.Cells.Item(1,10).Value2) {
        'No fixtures currently require manual entry. Daily Update checks automatic results first.'
    } elseif ($manualIssues.Count) {
        '{0} manual row issue(s). Review the Status column and correct the score cells before retrying.' -f $manualIssues.Count
    } else {
        'Saved scores stay with their fixture. Use Status and Conflict ID to follow up after each update.'
    }
    Protect-V32Results $sheet
    return $added
}

function Protect-V32Results($Sheet) {
    $missing = [Type]::Missing
    $Sheet.Protect('', $true, $true, $true, $false, $missing, $missing, $missing, $missing, $missing, $missing,
        $missing, $missing, $missing, $true, $missing)
}
