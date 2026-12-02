function Set-V32ResultsView($Sheet) {
    Set-V32Banner $Sheet 'Results Input' 'Enter or paste only Home Score and Away Score. Dates follow the NBA Eastern calendar.' 'I'
    $Sheet.Range('A3:I3').Merge()
    $Sheet.Range('A3:I3').WrapText = $true
    $Sheet.Range('A3:I3').RowHeight = 32
    $Sheet.Range('A3').Value2 = 'The private launcher lists eligible fixtures here. Save and close Excel before importing scores.'
    Set-V32Values ($Sheet.Range('A5')) @('Fixture ID','NBA Date','Home','Away','Tipoff UTC','Home Score',
        'Away Score','Status','Conflict ID','Fixture Key') -Across
    $table = $Sheet.ListObjects.Add(1, $Sheet.Range('A5:J6'), [Type]::Missing, 1)
    $table.Name = 'V32ResultsInput'
    $table.TableStyle = 'TableStyleMedium2'
    Set-V32Header $table.HeaderRowRange
    $Sheet.Range('A:A').ColumnWidth = 19
    $Sheet.Range('B:B').ColumnWidth = 14
    $Sheet.Range('C:D').ColumnWidth = 9
    $Sheet.Range('E:E').ColumnWidth = 28
    $Sheet.Range('F:G').ColumnWidth = 13
    $Sheet.Range('H:H').ColumnWidth = 40
    $Sheet.Range('I:I').ColumnWidth = 18
    $Sheet.Range('J:J').EntireColumn.Hidden = $true
    $Sheet.Range('A6:J6').NumberFormat = '@'
    $Sheet.Range('F6:G6').NumberFormat = '0'
    $Sheet.Range('F6:G6').Locked = $false
    $Sheet.Range('F6:G6').Interior.Color = $v32Input
    Add-V32Integer ($Sheet.Range('F6:G6')) 1 250
    Add-V32Rule ($Sheet.Range('F6:G10000')) '=AND(ISNUMBER($F6),ISNUMBER($G6),$F6=$G6)' $v32Red
    Add-V32Rule ($Sheet.Range('H6:I10000')) '=OR($I6<>"",ISNUMBER(SEARCH("invalid",$H6)),ISNUMBER(SEARCH("differs",$H6)))' $v32Red
    Protect-V32Results $Sheet
}

function Set-V32JournalView($Sheet) {
    Set-V32Banner $Sheet 'Forecast Journal' 'Issued pregame forecasts and corresponding results. Use the filters to find a fixture, model, date or result status.' 'P'
    $Sheet.Range('A3:P3').Merge()
    $Sheet.Range('A3').Value2 = 'Unresolved games have blank scores and errors. Unhide columns Z:AT for forecast roles, fixture IDs, source hashes and predictors.'
    $Sheet.Range('A3:P3').WrapText = $true
    $Sheet.Range('A3:P3').RowHeight = 31
    $Sheet.Range('A:AT').ColumnWidth = 14
    $Sheet.Range('B:C,J:L').ColumnWidth = 11
    $Sheet.Range('U:U').ColumnWidth = 24
    $Sheet.Range('V:V').ColumnWidth = 30
    $Sheet.Range('W:X').ColumnWidth = 22
    $Sheet.Range('Z:AT').EntireColumn.Hidden = $true
    $Sheet.Range('A:A').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('D:E').NumberFormat = '0.0%'
    $Sheet.Range('F:G,M:P,S:T,Y:Y').NumberFormat = '0.0'
    $Sheet.Range('Q:R').NumberFormat = '0.000'
    $Sheet.Range('L:L').NumberFormat = '[=1]"Yes";[=0]"No";General'
    Set-V32Header ($Sheet.ListObjects.Item('V32Journal').HeaderRowRange)
    Add-V32Rule ($Sheet.Range('L6:L100000')) '=AND(ISNUMBER($L6),$L6=1)' $v32Input
    Add-V32Rule ($Sheet.Range('L6:L100000')) '=AND(ISNUMBER($L6),$L6=0)' $v32Red
    Add-V32Rule ($Sheet.Range('W6:W100000')) '=$W6="conflict"' $v32Red
    Add-V32Rule ($Sheet.Range('W6:W100000')) '=OR($W6="scheduled",$W6="awaiting_result",$W6="fixture_revised")' $v32Input
}

function Add-V32NamedSeries($Book, $Chart, [string]$Label, [string]$X, [string]$Y, [int]$Color) {
    $quoted = "'" + $Book.Name.Replace("'", "''") + "'"
    $series = $Chart.SeriesCollection().NewSeries()
    $series.Formula = '=SERIES({0},{1}!{2},{1}!{3},{4})' -f $Label,$quoted,$X,$Y,$Chart.SeriesCollection().Count
    $series.Format.Line.ForeColor.RGB = $Color
}

function Add-V32SpillName($Book, [string]$Name, [string]$SheetName, [string]$Column, [int]$Row, [string]$BaseColumn) {
    $sheet = "'" + $SheetName + "'"
    $address = '${0}${1}' -f $Column,$Row
    $reference = '={0}!{1}:INDEX({0}!${2}:${2},{3}+IFERROR(ROWS({0}!${4}${5}#),1))' -f $sheet,$address,$Column,($Row-1),$BaseColumn,$Row
    $null = $Book.Names.Add($Name, $reference)
}

function Set-V32EloView($Book, $Sheet, $Excel) {
    Set-V32Banner $Sheet 'Elo Tracker' 'Ratings before and after the selected NBA Eastern date. The daily ranking includes all 30 teams.' 'T'
    $Sheet.Range('A:A').ColumnWidth = 12
    $Sheet.Range('B:B').ColumnWidth = 14
    $Sheet.Range('C:I').ColumnWidth = 14
    $Sheet.Range('J:J').ColumnWidth = 4
    $Sheet.Range('K:K').ColumnWidth = 17
    $Sheet.Range('L:T').ColumnWidth = 12
    $Sheet.Range('A4').Value2 = 'NBA Date'
    $Sheet.Range('B4').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B4').Interior.Color = $v32Input
    $Sheet.Range('D4').Value2 = 'Viewing Date'
    $Sheet.Range('E4').Formula2 = '=IF(ISNUMBER(B4),B4,IF(COUNT(V32EloDaily[Date]),MAX(V32EloDaily[Date]),""))'
    $Sheet.Range('E4').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('A5:B5').Merge()
    $Sheet.Range('A5').Value2 = 'Data updated UTC'
    $Sheet.Range('C5:E5').Merge()
    $Sheet.Range('C5').Formula2 = '=IFERROR(INDEX(V32EloDaily[Data Updated UTC],1)&"","")'
    $Sheet.Range('F5:I5').Merge()
    $Sheet.Range('F5').Value2 = 'Leave NBA Date blank for the latest available ratings.'
    $Sheet.Range('F5:I5').WrapText = $true
    $Sheet.Range('A5:I5').RowHeight = 34
    $Sheet.Range('K4').Value2 = 'Compare teams'
    $Sheet.Range('L4:N4').Interior.Color = $v32Input
    Set-V32Values ($Sheet.Range('L4')) @('BOS','NYK','LAL') -Across
    Add-V32List ($Sheet.Range('L4:N4')) '=V3TeamIds' 'Select up to three NBA teams for the history chart.'
    $Sheet.Range('P4').Value2 = 'Chart days'
    $Sheet.Range('Q4').Value2 = 365
    $Sheet.Range('Q4').Interior.Color = $v32Input
    Add-V32Integer ($Sheet.Range('Q4')) 30 3650
    Set-V32Values ($Sheet.Range('A7')) @('Rank','Team','Elo Before','Elo After','Elo Change','Games Today',
        'Games Played','Last 5 Win Rate','Last 5 Margin') -Across
    Set-V32Header ($Sheet.Range('A7:I7'))
    $Sheet.Range('B8').Formula2 = '=IFERROR(SORT(FILTER(CHOOSECOLS(V32EloDaily,2,4,5,6,7,9,10,13),(V32EloDaily[Date]=$E$4)*ISNUMBER(V32EloDaily[Date])),3,-1),"")'
    $Sheet.Range('A8').Formula2 = '=IF(B8="","",SEQUENCE(ROWS(B8#)))'
    $Sheet.Range('C8:E38,I8:I38').NumberFormat = '0.0'
    $Sheet.Range('H8:H38').NumberFormat = '0%'
    $Sheet.Range('A40:I40').Merge()
    $Sheet.Range('A40:I40').WrapText = $true
    $Sheet.Range('A40:I40').RowHeight = 31
    $Sheet.Range('A40').Value2 = 'Games played and five-game form reflect the state after the date. Earlier dates feed that day''s pregame forecasts.'
    Add-V32Rule ($Sheet.Range('E8:E37')) '=AND(ISNUMBER(E8),E8>0)' $v32Input
    Add-V32Rule ($Sheet.Range('E8:E37')) '=AND(ISNUMBER(E8),E8<0)' $v32Red
    $Sheet.Range('AA6').Formula2 = '=FILTER(V32EloDaily[Date],(V32EloDaily[Team]="ATL")*(V32EloDaily[Date]<=$E$4)*(V32EloDaily[Date]>$E$4-$Q$4),"")'
    $Sheet.Range('AA:AA').NumberFormat = 'yyyy-mm-dd'
    foreach ($pair in @(@('AB','L'), @('AC','M'), @('AD','N'))) {
        $Sheet.Range(($pair[0] + '6')).Formula2 = '=FILTER(V32EloDaily[Elo After],(V32EloDaily[Team]=${0}$4)*(V32EloDaily[Date]<=$E$4)*(V32EloDaily[Date]>$E$4-$Q$4),NA())' -f $pair[1]
    }
    Add-V32SpillName $Book 'V32EloChartDates' $Sheet.Name 'AA' 6 'AA'
    Add-V32SpillName $Book 'V32EloChartOne' $Sheet.Name 'AB' 6 'AA'
    Add-V32SpillName $Book 'V32EloChartTwo' $Sheet.Name 'AC' 6 'AA'
    Add-V32SpillName $Book 'V32EloChartThree' $Sheet.Name 'AD' 6 'AA'
    $Excel.Calculate()
    $object = $Sheet.ChartObjects().Add($Sheet.Range('K7').Left,$Sheet.Range('K7').Top,626,375)
    $object.Name = 'Elo Rating History'
    $chart = $object.Chart
    $chart.ChartType = 4
    $chart.PlotVisibleOnly = $false
    $chart.HasTitle = $true
    $chart.ChartTitle.Text = 'Elo after the NBA date'
    $chart.HasLegend = $true
    Add-V32NamedSeries $Book $chart '''Elo Tracker''!$L$4' 'V32EloChartDates' 'V32EloChartOne' $v32Teal
    Add-V32NamedSeries $Book $chart '''Elo Tracker''!$M$4' 'V32EloChartDates' 'V32EloChartTwo' 0xAE6831
    Add-V32NamedSeries $Book $chart '''Elo Tracker''!$N$4' 'V32EloChartDates' 'V32EloChartThree' 0x3D70B3
    $chart.Axes(1).CategoryType = 3
    $chart.Axes(1).TickLabels.NumberFormat = 'mmm yy'
    $Sheet.Range('AA:AD').EntireColumn.Hidden = $true
}

function Set-V32LearningView($Book, $Sheet, $Excel) {
    Set-V32Banner $Sheet 'Learning Monitor' 'Prospective quality by model and window. Paired comparisons use the same completed fixtures.' 'T'
    $Sheet.Range('A:A').ColumnWidth = 24
    $Sheet.Range('B:S').ColumnWidth = 12
    $Sheet.Range('T:T').ColumnWidth = 30
    $Sheet.Range('V:AC').ColumnWidth = 16
    $Sheet.Range('AE:AV').ColumnWidth = 16
    $Sheet.Range('A3:T3').Merge()
    $Sheet.Range('A3:T3').WrapText = $true
    $Sheet.Range('A3:T3').RowHeight = 31
    $Sheet.Range('A3').Value2 = 'Use the Settled Forecasts count to judge sample size. Calibration is displayed only when enough settled observations are available.'
    Set-V32Band ($Sheet.Range('A5:T5')) 'By model and rolling window'
    Set-V32Band ($Sheet.Range('V5:AC5')) 'Reliability bins'
    Set-V32Band ($Sheet.Range('AE5:AV5')) 'Champion and challenger on common fixtures'
    foreach ($name in @('V32Learning','V32Calibration','V32Comparison')) {
        Set-V32Header ($Sheet.ListObjects.Item($name).HeaderRowRange)
    }
    $Sheet.Range('G:H,S:S,X:Y,AA:AB,AM:AM').NumberFormat = '0.0%'
    $Sheet.Range('I:L,AK:AL,AN:AO').NumberFormat = '0.000'
    $Sheet.Range('M:R,AP:AU').NumberFormat = '0.00'
    $Sheet.Range('AI:AJ').NumberFormat = 'yyyy-mm-dd'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Learning Monitor'!AX4", [Type]::Missing, 'Calibration chart')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Learning Monitor'!AE5", [Type]::Missing, 'Paired comparison')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F4'), '', "'Learning Monitor'!V5", [Type]::Missing, 'Reliability bins')
    $Sheet.Range('AX:AY').ColumnWidth = 22
    $Sheet.Range('AX4').Value2 = 'Model ID'
    $Sheet.Range('AY4').Value2 = 'v3'
    $Sheet.Range('AY4').Interior.Color = $v32Input
    Add-V32List ($Sheet.Range('AY4')) '=V32ModelIds' 'Choose the model for the calibration chart.'
    $Sheet.Range('AX5:BE5').Merge()
    $Sheet.Range('AX5').Formula2 = '=IF(COUNT(BG7),"All settled games. The diagonal marks ideal calibration.","Calibration appears when the selected model has enough settled forecasts.")'
    $Sheet.Range('BG7').Formula2 = '=FILTER(V32Calibration[Mean Prediction],(V32Calibration[Model Version]=$AY$4)*(V32Calibration[Window]="all"),NA())'
    $Sheet.Range('BH7').Formula2 = '=FILTER(V32Calibration[Observed Rate],(V32Calibration[Model Version]=$AY$4)*(V32Calibration[Window]="all"),NA())'
    $Sheet.Range('BI7').Value2 = 0
    $Sheet.Range('BI8').Value2 = 1
    $null = $Book.Names.Add('V32CalibrationIdeal', '=''Learning Monitor''!$BI$7:$BI$8')
    Add-V32SpillName $Book 'V32CalibrationX' $Sheet.Name 'BG' 7 'BG'
    Add-V32SpillName $Book 'V32CalibrationY' $Sheet.Name 'BH' 7 'BG'
    $Excel.Calculate()
    $object = $Sheet.ChartObjects().Add($Sheet.Range('AX7').Left,$Sheet.Range('AX7').Top,540,330)
    $object.Name = 'Forecast Calibration'
    $chart = $object.Chart
    $chart.ChartType = 74
    $chart.PlotVisibleOnly = $false
    $chart.HasTitle = $true
    $chart.ChartTitle.Text = 'Predicted probability and observed home win rate'
    $chart.HasLegend = $true
    Add-V32NamedSeries $Book $chart '"Ideal"' 'V32CalibrationIdeal' 'V32CalibrationIdeal' 0xA0A0A0
    Add-V32NamedSeries $Book $chart '"Observed"' 'V32CalibrationX' 'V32CalibrationY' $v32Teal
    foreach ($axis in @(1,2)) {
        $chart.Axes($axis).MinimumScale = 0
        $chart.Axes($axis).MaximumScale = 1
        $chart.Axes($axis).TickLabels.NumberFormat = '0%'
    }
    $Sheet.Range('BG:BI').EntireColumn.Hidden = $true
}

function Set-V32RegistryView($Book, $Sheet) {
    Set-V32Banner $Sheet 'Model Registry' 'Compare validation evidence and inspect active or archived model versions before changing the champion.' 'P'
    $Sheet.Range('A:C').ColumnWidth = 23
    $Sheet.Range('D:D').ColumnWidth = 31
    $Sheet.Range('E:J').ColumnWidth = 15
    $Sheet.Range('K:K').ColumnWidth = 48
    $Sheet.Range('L:N').ColumnWidth = 15
    $Sheet.Range('O:P').ColumnWidth = 34
    $Sheet.Range('A3:P3').Merge()
    $Sheet.Range('A3').Value2 = 'Validated choices remain subject to the chronological evaluation and approval checks in the launcher.'
    $Sheet.Range('E:G').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('M:N').NumberFormat = '0.000'
    $Sheet.Range('C:C').NumberFormat = '[=1]"Yes";[=0]"No";General'
    Set-V32Header ($Sheet.ListObjects.Item('V32Registry').HeaderRowRange)
    Add-V32Rule ($Sheet.Range('A6:C500')) '=$C6=1' $v32Input
    Add-V32Rule ($Sheet.Range('B6:B500')) '=$B6="Rejected"' $v32Red
    $null = $Book.Names.Add('V32ModelIds', '=V32Registry[Model ID]')
}

function Set-V32ControlView($Book, $Sheet, [bool]$Private) {
    $suffix = if ($Private) { ' Save and close this workbook, then run update_forecasts.cmd.' } else { ' The published workbook opens with Demo forecasts.' }
    Set-V32Banner $Sheet 'Control Panel' ('Configure operations and view the last update.' + $suffix) 'H'
    $widths = @(29,22,13,39,12,20,16,30)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    $Sheet.Range('J:J').ColumnWidth = 24
    $Sheet.Range('K:R').ColumnWidth = 14
    Set-V32Band ($Sheet.Range('A4:D4')) 'Launcher operations'
    Set-V32Band ($Sheet.Range('F4:H4')) 'Latest update'
    $operations = @(
        @('Daily Update','Refresh the schedule and finals, replay Elo and issue new forecasts.'),
        @('Import Manual Results','Import saved Home Score and Away Score from Results Input.'),
        @('Force API Refresh','Pull the selected dates from the API again.'),
        @('Full Data Refresh','Rebuild the source history after reviewing the request estimate.'),
        @('Rebuild Team Ratings','Recompute ratings and features from the current local history.'),
        @('Train New Model','Fit a challenger with the saved settings.'),
        @('Evaluate Models','Run a chronological comparison and review validation evidence.'),
        @('Change Active Model','Select a model and record a reason for the change.'),
        @('Backup Database','Save the SQLite database and versioned model artifacts.'),
        @('Resolve Result Conflict','Review competing scores and record a correction decision.')
    )
    for ($i = 0; $i -lt $operations.Count; $i++) {
        $row = $i + 5
        $Sheet.Range("A$row").Value2 = $operations[$i][0]
        $Sheet.Range("A$row").Font.Bold = $true
        $Sheet.Range("B${row}:D${row}").Merge()
        $Sheet.Range("B$row").Value2 = $operations[$i][1]
    }
    Set-V32Band ($Sheet.Range('A16:D16')) 'Saved settings'
    $settings = @(
        @('Training Start Season','V32TrainingStartSeason',$null,'First season end year. Leave blank for available history.'),
        @('Training End Season','V32TrainingEndSeason',$null,'Last season end year. Leave blank for the latest available season.'),
        @('Training Window','V32TrainingWindow','Expanding','Expanding or a limited rolling window.'),
        @('Rolling Seasons','V32RollingSeasons',4,'Used only with a rolling window.'),
        @('Elo Variant','V32EloVariant','E0','Classic Elo is currently supported for live use.'),
        @('Model Family','V32ModelFamily','Ridge','Ridge supports the verified training workflow.'),
        @('Review After','V32ReviewAfter',100,'New observations before reviewing the need to train.'),
        @('Train After','V32TrainAfter',400,'New observations before candidate training is due.'),
        @('Automatic Candidate Training','V32AutoTrain','Off','On may train a challenger. Model activation requires a separate action.'),
        @('Model ID','V32SelectedModel',$null,'Select an eligible model or type ROLLBACK.'),
        @('Reason','V32OperationReason',$null,'Record the reason for an activation or result correction.'),
        @('Force Refresh Start','V32RefreshStart',$null,'First NBA Eastern date for Force API Refresh.'),
        @('Force Refresh End','V32RefreshEnd',$null,'Last NBA Eastern date for Force API Refresh.'),
        @('Result Conflict ID','V32ConflictId',$null,'Copy the ID from the Result conflicts table.'),
        @('Result Preference','V32ConflictPreference',$null,'Choose which score to retain after reviewing the evidence.')
    )
    for ($i = 0; $i -lt $settings.Count; $i++) {
        $row = $i + 17
        $entry = $settings[$i]
        $Sheet.Range("A$row").Value2 = $entry[0]
        $Sheet.Range("A$row").WrapText = $true
        $value = $Sheet.Range("B$row")
        $value.Interior.Color = $v32Input
        if ($entry[2] -is [int]) { $value.Value2 = [double]$entry[2] }
        elseif ($null -ne $entry[2]) { $value.Value2 = [string]$entry[2] }
        $null = $Book.Names.Add($entry[1], ('=''Control Panel''!$B${0}' -f $row))
        $Sheet.Range("C${row}:D${row}").Merge()
        $Sheet.Range("C${row}:D${row}").WrapText = $true
        $Sheet.Range("C$row").Value2 = $entry[3]
        $Sheet.Range("A${row}:D${row}").RowHeight = 28
    }
    Add-V32Integer ($Sheet.Range('B17:B18')) 2019 2100
    $options = $Book.Worksheets.Item('V32 Sources')
    Set-V32Values ($options.Range('AR2')) @('Expanding','Rolling')
    Set-V32Values ($options.Range('AS2')) @('E0')
    Set-V32Values ($options.Range('AT2')) @('Ridge')
    Set-V32Values ($options.Range('AU2')) @('Off','On')
    Set-V32Values ($options.Range('AV2')) @('api','manual')
    $null = $Book.Names.Add('V32WindowOptions', '=''V32 Sources''!$AR$2:$AR$3')
    $null = $Book.Names.Add('V32EloOptions', '=''V32 Sources''!$AS$2')
    $null = $Book.Names.Add('V32FamilyOptions', '=''V32 Sources''!$AT$2')
    $null = $Book.Names.Add('V32AutoOptions', '=''V32 Sources''!$AU$2:$AU$3')
    $null = $Book.Names.Add('V32ResultOptions', '=''V32 Sources''!$AV$2:$AV$3')
    Add-V32List ($Sheet.Range('B19')) '=V32WindowOptions' 'Select the training window.'
    Add-V32Integer ($Sheet.Range('B20')) 1 9
    Add-V32List ($Sheet.Range('B21')) '=V32EloOptions' 'Classic Elo (E0).'
    Add-V32List ($Sheet.Range('B22')) '=V32FamilyOptions' 'Ridge regression.'
    Add-V32Integer ($Sheet.Range('B23:B24')) 1 10000
    Add-V32List ($Sheet.Range('B25')) '=V32AutoOptions' 'Permit automatic candidate training when due.'
    Add-V32List ($Sheet.Range('B26')) '=V32ModelIds' 'Select a model shown in Model Registry or type ROLLBACK.'
    $Sheet.Range('B26').Validation.ShowError = $false
    $Sheet.Range('B27,B30').NumberFormat = '@'
    $Sheet.Range('B28:B29').NumberFormat = 'yyyy-mm-dd'
    Add-V32List ($Sheet.Range('B31')) '=V32ResultOptions' 'Select the result source to keep.'
    $summary = @('Last Operation','Operation Status','Message','Active Model','Last Training UTC','Last Trained Model','Active Model Training Games','Training Games',
        'New Eligible Training Games','New Settled Champion Forecasts','Issued Forecasts','Settled Forecasts',
        'Last Verified API Update UTC','Requests This Operation','HTTP 429 This Operation','Elo Through NBA Date',
        'Data Completeness','Result Conflicts','Training Readiness')
    for ($i = 0; $i -lt $summary.Count; $i++) {
        $row = $i + 5
        $Sheet.Range("F${row}:G${row}").Merge()
        $Sheet.Range("F$row").Value2 = $summary[$i]
        $Sheet.Range("H$row").Formula2 = '=LET(found,XLOOKUP(F{0},V32ControlStatus[Item],V32ControlStatus[Value],""),IF(found="","",found))' -f $row
        $Sheet.Range("H$row").WrapText = $true
        $Sheet.Range("H$row").Interior.Color = $v32Pale
    }
    $Sheet.Range('F7:H7').RowHeight = 44
    $Sheet.Range('F21:H21').RowHeight = 42
    $Sheet.Range('F23:H23').RowHeight = 36
    Add-V32Rule ($Sheet.Range('H6')) '=OR(H6="Error",H6="Blocked")' $v32Red
    Add-V32Rule ($Sheet.Range('H6')) '=H6="Success"' $v32Input
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F24'), '', "'Results Input'!A1", [Type]::Missing, 'Enter scores')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F25'), '', "'Model Registry'!A1", [Type]::Missing, 'Model registry')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F26'), '', "'Control Panel'!J33", [Type]::Missing, 'Result conflicts')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F27'), '', "'Control Panel'!A33", [Type]::Missing, 'Operation log')
    Set-V32Band ($Sheet.Range('A32:H32')) 'Operation log'
    Set-V32Band ($Sheet.Range('J32:R32')) 'Result conflicts'
    Set-V32Header ($Sheet.ListObjects.Item('V32OperationLog').HeaderRowRange)
    Set-V32Header ($Sheet.ListObjects.Item('V32Conflicts').HeaderRowRange)
    $Sheet.Range('L:L').NumberFormat = 'yyyy-mm-dd'
    Add-V32Rule ($Sheet.Range('C34:C84')) '=$C34="Error"' $v32Red
}

function Set-V32ReplayView($Sheet) {
    Set-V32Banner $Sheet 'Historical Replay' 'Stored historical forecasts from chronologically evaluated cohorts. History Quality reports their metrics.' 'L'
    $Sheet.Range('A:L').ColumnWidth = 15
    $Sheet.Range('I:I').ColumnWidth = 30
    $Sheet.Range('A4').Value2 = 'NBA Date'
    $Sheet.Range('B4').Formula2 = '=IF(''Game Inputs''!$B$8="Historical Replay",''Game Inputs''!$B$5,IF(COUNT(V31HistoricalRows[game_date]),MAX(V31HistoricalRows[game_date]),""))'
    $Sheet.Range('B4').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('D4:G4').Merge()
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('D4'), '', "'Game Inputs'!B8", [Type]::Missing, 'Choose Historical Replay and set the date')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('I4'), '', "'Dashboard'!A1", [Type]::Missing, 'Open Dashboard')
    Set-V32Values ($Sheet.Range('A6')) @('Home','Away','Home Win','Away Win','Predicted Margin','Predicted Total',
        'Actual Home','Actual Away','Model Version','Training Season','Validation Role','Fixture ID') -Across
    Set-V32Header ($Sheet.Range('A6:L6'))
    $Sheet.Range('A7').Formula2 = '=FILTER(CHOOSECOLS(V31HistoricalRows,5,6,17,18,21,22,7,8,29,31,30,1),(V31HistoricalRows[game_date]=$B$4)*ISNUMBER(V31HistoricalRows[game_date]),"No stored forecasts for this date.")'
    $Sheet.Range('C:D').NumberFormat = '0.0%'
    $Sheet.Range('E:F').NumberFormat = '0.0'
    $Sheet.Range('L:L').ColumnWidth = 22
}

function Set-V32Guide($Book) {
    $guide = $Book.Worksheets.Item('Guide')
    Set-V32Band ($guide.Range('A18:H18')) 'Daily journal'
    $instructions = @(
        'Open Control Panel to review update status, choose settings or check training readiness.',
        'For a manual result, paste points into the two score columns on Results Input. Save and close the workbook.',
        'Double-click update_forecasts.cmd, choose an operation and wait for its status. Open the saved workbook again to see the refreshed tables.',
        'For a current matchup, select Current Forecast in Game Inputs and choose a game from the date shown in Daily Forecasts. Dashboard gives the detailed forecast.',
        'Forecast Journal records issued forecasts. Elo Tracker shows daily team ratings. Learning Monitor reports prospective quality.'
    )
    for ($i = 0; $i -lt $instructions.Count; $i++) {
        $row = $i + 19
        $line = $guide.Range("A${row}:H${row}")
        $line.Merge()
        $line.WrapText = $true
        $line.RowHeight = 32
        $guide.Range("A$row").Value2 = '  ' + $instructions[$i]
    }
    $change = $Book.Worksheets.Item('Changelog')
    Set-V32Band ($change.Range('A12:H12')) 'v3.2'
    $change.Range('A13:H13').Merge()
    $change.Range('A13:H13').WrapText = $true
    $change.Range('A13:H13').RowHeight = 36
    $change.Range('A13').Value2 = '  Added the forecast journal, manual results, Elo history, learning metrics and model controls.'
}
