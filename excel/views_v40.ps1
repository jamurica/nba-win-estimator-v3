function Get-V40Cell([string]$Column, [string]$Index, [switch]$Number) {
    $value = 'INDEX(V40Slate[{0}],{1})' -f $Column,$Index
    $present = if ($Number) { 'ISNUMBER(' + $value + ')' } else { $value + '<>""' }
    return 'IF({0}="","",IF({1},{2},""))' -f $Index,$present,$value
}

function Set-V40Utc($Cell, [string]$Column, [string]$Index) {
    $lookup = Get-V40Cell $Column $Index
    $Cell.Formula2 = '=SUBSTITUTE(LEFT({0},16),"T"," ")' -f $lookup
}

function Set-V40ForecastView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'The Champion supplies the production forecast. v4.0 candidates appear as shadow forecasts.' }
                else { 'Demo forecasts for fictional examples. Change the selected matchup in Game Inputs.' }
    Set-V32Banner $Sheet 'Ensemble Forecast' $subtitle 'L'
    $widths = @(21,12,12,12,12,12,12,12,12,15,20,20)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    $Sheet.Range('A4:L8').RowHeight = 24
    $Sheet.Range('A6:L6').RowHeight = 32
    foreach ($span in @('B4:H4','I4:L4','B5:C5','D5:E5','F5:G5','H5:I5','J5:L5','B6:L6',
                        'B7:C7','D7:E7','F7:G7','H7:I7','J7:L7','B8:G8','H8:I8','J8:L8')) {
        $Sheet.Range($span).Merge()
    }
    $labels = [ordered]@{
        A4='NBA matchup'; A5='NBA Eastern date'; D5='Box scores through'; H5='Slate status';
        A6='Slate update'; A7='Tipoff UTC'; D7='Box scores read UTC'; H7='Issued UTC';
        A8='Candidate version'; H8='Fusion method'
    }
    foreach ($cell in $labels.Keys) {
        $Sheet.Range($cell).Value2 = $labels[$cell]
        $Sheet.Range($cell).Font.Bold = $true
    }
    $expectedMode = if ($Private) { 'Current Forecast' } else { 'Demo' }
    $Sheet.Range('B4').Formula2 = '=IF(OR(''Game Inputs''!$B$8<>"{0}",''Game Inputs''!$B$9="",NOT(Calculation!$B$9)),"",''Game Inputs''!$B$9)' -f $expectedMode
    $Sheet.Range('B4').Interior.Color = $v32Pale
    $Sheet.Range('B4').Font.Bold = $true
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('I4'), '', "'Game Inputs'!B9", [Type]::Missing, 'Choose matchup')
    $Sheet.Range('N5').Formula2 = '=IFERROR(MATCH("status",V40Slate[Row type],0),"")'
    $Sheet.Range('B5').Formula2 = '=' + (Get-V40Cell 'NBA date' '$N$11' -Number)
    $Sheet.Range('F5').Formula2 = '=' + (Get-V40Cell 'Box scores through' '$N$5' -Number)
    $Sheet.Range('B5,F5').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B5,F5').HorizontalAlignment = -4131
    $Sheet.Range('J5').Formula2 = '=PROPER(SUBSTITUTE({0},"_"," "))' -f (Get-V40Cell 'Status' '$N$5')
    $Sheet.Range('J5:L5').Interior.Color = $v32Pale
    $defaultMessage = if ($Private) { 'Run Daily Update to load an ensemble slate.' } else { 'Choose a fictional matchup in Game Inputs.' }
    $Sheet.Range('B6').Formula2 = '=IF(''Game Inputs''!$B$8<>"{0}","Select {0} in Game Inputs.",IF($N$5="","{1}",IF(AND(''Game Inputs''!$B$9<>"",$B$4=""),Calculation!$B$8,{2})))' -f
        $expectedMode,$defaultMessage,(Get-V40Cell 'Details' '$N$5')
    $Sheet.Range('B6:L6').WrapText = $true
    Set-V40Utc ($Sheet.Range('B7')) 'Tipoff UTC' '$N$11'
    Set-V40Utc ($Sheet.Range('F7')) 'Box scores read UTC' '$N$5'
    Set-V40Utc ($Sheet.Range('J7')) 'Issued UTC' 'IF(ISNUMBER($B$16),$N$16,$N$11)'
    $Sheet.Range('B8').Formula2 = '=' + (Get-V40Cell 'Model version' '$N$5')
    $Sheet.Range('J8').Formula2 = '=IF(ISNUMBER($B$16),PROPER({0}),"")' -f (Get-V40Cell 'Strategy' '$N$16')
    Add-V32Rule ($Sheet.Range('J5:L5')) '=OR($J$5="Error",$J$5="Stale")' $v32Red
    Add-V32Rule ($Sheet.Range('J5:L5')) '=$J$5="Fallback"' 0xD6EDFC

    Set-V32Band ($Sheet.Range('A9:L9')) 'Expected score by model'
    $metrics = @('Home points','Away points','Home margin','Total points','Home win','Away win','Margin weight','Total weight')
    Set-V32Values ($Sheet.Range('A10')) (@('Model') + $metrics + @('Status', 'Details')) -Across
    $Sheet.Range('K10:L10').Merge()
    Set-V32Header ($Sheet.Range('A10:L10'))
    $Sheet.Range('B10:J10').HorizontalAlignment = -4108
    $models = @('Champion','M1','M2','M3','M4','ensemble')
    $modelLabels = @('Champion','M1  Ridge','M2  Opponent','M3  Possession','M4  Boosting','Ensemble')
    $Sheet.Range('A11:L16').RowHeight = 27
    $Sheet.Range('B11:E16').NumberFormat = '0.0'
    $Sheet.Range('D11:D16').NumberFormat = '+0.0;-0.0;0.0'
    $Sheet.Range('F11:I16').NumberFormat = '0.0%'
    for ($i = 0; $i -lt $models.Count; $i++) {
        $row = $i + 11
        $index = '$N$' + $row
        $Sheet.Range("A$row").Value2 = $modelLabels[$i]
        $Sheet.Range("N$row").Formula2 = '=IF($B$4="","",IFERROR(MATCH($B$4&"|{0}",V40Slate[Matchup variant],0),""))' -f $models[$i]
        for ($j = 0; $j -lt $metrics.Count; $j++) {
            $Sheet.Cells.Item($row, $j+2).Formula2 = '=' + (Get-V40Cell $metrics[$j] $index -Number)
        }
        $Sheet.Range("J$row").Formula2 = '=' + (Get-V40Cell 'Status' $index)
        $details = $Sheet.Range("K${row}:L${row}")
        $details.Merge()
        $details.WrapText = $true
        $Sheet.Range("K$row").Formula2 = '=' + (Get-V40Cell 'Details' $index)
        if ($i % 2 -eq 1) { $Sheet.Range("A${row}:L${row}").Interior.Color = 0xF9F6F2 }
    }
    $Sheet.Range('A16:L16').Interior.Color = $v32Pale
    $Sheet.Range('A16:J16').Font.Bold = $true
    Add-V32Rule ($Sheet.Range('J11:J16')) '=$J11="Unavailable"' $v32Red
    Add-V32Rule ($Sheet.Range('J11:J16')) '=$J11="Fallback"' 0xD6EDFC

    Set-V32Band ($Sheet.Range('A18:I18')) 'Prediction intervals'
    $limits = @(foreach ($level in @(80,95)) {
        foreach ($target in $v40Targets.Values) { '{0} {1}%' -f $target,$level }
    })
    Set-V32Values ($Sheet.Range('A19')) (@('Model') + $limits) -Across
    Set-V32Header ($Sheet.Range('A19:I19'))
    $Sheet.Range('B19:I25').HorizontalAlignment = -4108
    $Sheet.Range('A20:I25').RowHeight = 19
    for ($i = 0; $i -lt $modelLabels.Count; $i++) {
        $row = $i + 20
        $index = '$N$' + ($i + 11)
        $Sheet.Range("A$row").Value2 = $modelLabels[$i]
        for ($j = 0; $j -lt $limits.Count; $j++) {
            $low = 'INDEX(V40Slate[{0} low],{1})' -f $limits[$j],$index
            $high = 'INDEX(V40Slate[{0} high],{1})' -f $limits[$j],$index
            $Sheet.Cells.Item($row, $j+2).Formula2 = '=IF({0}="","",IF(COUNT({1},{2})=2,TEXT({1},"0")&" to "&TEXT({2},"0"),""))' -f
                $index,$low,$high
        }
        if ($i % 2 -eq 1) { $Sheet.Range("A${row}:I${row}").Interior.Color = 0xF9F6F2 }
    }
    $Sheet.Range('A25:I25').Interior.Color = $v32Pale
    $Sheet.Range('A25:I25').Font.Bold = $true
    $Sheet.Range('A27:L27').Merge()
    $Sheet.Range('A27').Value2 = 'Scores and intervals are rounded for display. Margin is home points minus away points.'
    $Sheet.Range('A27').Font.Italic = $true
    $Sheet.Range('N:N').EntireColumn.Hidden = $true
}

function Set-V40ComparisonView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Filter Cohort, Season end and Phase to compare models on the same fixtures.' }
                else { 'Fictional quality examples. Filter Cohort to switch between the two sample report types.' }
    Set-V32Banner $Sheet 'Model Comparison' $subtitle 'N'
    $Sheet.Range('A4:N4').Merge()
    $Sheet.Range('A4:N4').RowHeight = 22
    $Sheet.Range('A4').Formula2 = '=IF(COUNT(V40Comparison[Common games])=0,"No comparison exports loaded. Run Evaluate Ensemble Models.","Common games counts the shared sample. Blank metrics are unavailable.")'
    Set-V32Band ($Sheet.Range('A5:D5')) 'Evaluation cohort'
    Set-V32Band ($Sheet.Range('E5:G5')) 'Common sample'
    Set-V32Band ($Sheet.Range('H5:L5')) 'Point errors (MAE)'
    Set-V32Band ($Sheet.Range('M5:Q5')) 'Win probabilities'
    Set-V32Band ($Sheet.Range('R5:V5')) 'Point errors (RMSE)'
    Set-V32Band ($Sheet.Range('W5:Z5')) 'Signed point bias'
    Set-V32Band ($Sheet.Range('AA5:AC5')) 'Model availability'
    Set-V32Band ($Sheet.Range('AD5:AK5')) 'Prediction interval coverage'
    $Sheet.Range('A:A').ColumnWidth = 34
    $Sheet.Range('B:B').ColumnWidth = 34
    $Sheet.Range('C:C').ColumnWidth = 11
    $Sheet.Range('D:D').ColumnWidth = 38
    $Sheet.Range('E:AK').ColumnWidth = 12
    $Sheet.Range('AC:AC').ColumnWidth = 46
    $Sheet.Range('A6:AK6').HorizontalAlignment = -4108
    Set-V32Header ($Sheet.ListObjects.Item('V40Comparison').HeaderRowRange)
    $Sheet.Range('A6:AK6').RowHeight = 33
    $Sheet.Range('G:G,O:O,P:P,Q:Q,AB:AB,AD:AK').NumberFormat = '0.0%'
    $Sheet.Range('M:N').NumberFormat = '0.000'
    $Sheet.Range('H:L,R:Z').NumberFormat = '0.00'
    $Sheet.Range('C:C').NumberFormat = '0'
    $Sheet.Range('E:F,AA:AA').NumberFormat = '#,##0'
}

function Set-V40Navigation($Book, [bool]$Private) {
    $control = $Book.Worksheets.Item('Control Panel')
    Set-V32Band ($control.Range('J4:R4')) 'Ensemble operations'
    $control.Range('J5:R5').Merge()
    $control.Range('J6:R6').Merge()
    $control.Range('J5').Value2 = '12  Train Ensemble Candidate fits and registers shadow parameters.'
    $control.Range('J6').Value2 = '13  Evaluate Ensemble Models refreshes the comparison view.'
    $null = $control.Hyperlinks.Add($control.Range('J7'), '', "'Ensemble Forecast'!A1", [Type]::Missing, 'Ensemble Forecast')
    $null = $control.Hyperlinks.Add($control.Range('L7'), '', "'Model Comparison'!A1", [Type]::Missing, 'Model Comparison')
    $items = @('Ensemble Status','Ensemble Candidate','Ensemble Forecasts On Slate','Fallback Games On Slate',
               'Team Box Scores Through NBA Date','Team Box Score Snapshot Observed UTC','New Eligible Ensemble Training Games',
               'Ensemble Training Readiness')
    Set-V32Band ($control.Range('J9:R9')) 'Ensemble status'
    for ($i = 0; $i -lt $items.Count; $i++) {
        $row = $i + 10
        $control.Range("J${row}:M${row}").Merge()
        $control.Range("N${row}:R${row}").Merge()
        $control.Range("J$row").Value2 = $items[$i]
        $control.Range("N$row").Formula2 = '=IF(COUNTIF(V32ControlStatus[Item],J{0})=0,"",INDEX(V32ControlStatus[Value],MATCH(J{0},V32ControlStatus[Item],0)))' -f $row
        $control.Range("N${row}:R${row}").Interior.Color = $v32Pale
        $control.Range("N${row}:R${row}").WrapText = $true
    }
    $control.Range('J10:R10').RowHeight = 32
    $guide = $Book.Worksheets.Item('Guide')
    Set-V32Band ($guide.Range('A25:H25')) 'Score ensemble'
    $guide.Range('A26:H26').Merge()
    $guide.Range('A27:H27').Merge()
    $guide.Range('A26:H27').WrapText = $true
    $guide.Range('A26:H27').RowHeight = 30
    $guide.Range('A26').Value2 = '  Choose the matchup in Game Inputs. Ensemble Forecast shows expected scores, weights and prediction intervals.'
    $guide.Range('A27').Value2 = if ($Private) { '  Model Comparison shows matched retrospective and settled prospective fixtures. Train and evaluate through update_forecasts.cmd.' }
                               else { '  Model Comparison and Ensemble Forecast use fictional examples in this workbook.' }
    $change = $Book.Worksheets.Item('Changelog')
    Set-V32Band ($change.Range('A15:H15')) 'v4.0'
    $change.Range('A16:H16').Merge()
    $change.Range('A16:H16').WrapText = $true
    $change.Range('A16:H16').RowHeight = 33
    $change.Range('A16').Value2 = '  Added shadow score forecasts, model weights, prediction intervals and comparison cohorts.'
}

function Set-V40DailySpill($Cell, [string[]]$Columns) {
    $values = ($Columns | ForEach-Object {
        'IF(V40DailyEnsemble[{0}]="","",V40DailyEnsemble[{0}])' -f $_
    }) -join ','
    $Cell.Formula2 = '=FILTER(HSTACK({0}),(V40DailyEnsemble[Row type]="game")*(V40DailyEnsemble[NBA Eastern date]=$AM$4),"")' -f $values
}

function Set-V40DailyEnsembleView($Book, $Sheet, [bool]$Private) {
    Set-V32Banner $Sheet 'Daily Ensemble Forecasts' 'Select an NBA Eastern date. Tipoff times are shown in Poland time.' 'T'
    $widths = @(13,19,7,7,15,9,9,9,9,11,9,9,9,9,9,9,9,9,9,9,10,10,11,46,19,19,14,19,46,46,15,41,41,17,43)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    foreach ($span in @('B4:C4','E4:G4','H4:J4','L4:N4','P4:T4','B5:C5','D5:E5','F5:H5','I5:K5',
                        'L5:N5','O5:Q5','R5:T5','A6:T6','A7:T7')) { $Sheet.Range($span).Merge() }
    $labels = [ordered]@{
        A4='NBA date'; E4='Model metrics'; A5='Showing'; D5='Slate status'
        I5='Box scores through'; O5='Schedule read (PL)'
    }
    foreach ($cell in $labels.Keys) {
        $Sheet.Range($cell).Value2 = $labels[$cell]
        $Sheet.Range($cell).Font.Bold = $true
    }
    $Sheet.Range('A4:T5').RowHeight = 24
    $Sheet.Range('A6:T6').RowHeight = 27
    $Sheet.Range('A6:T6').WrapText = $true
    $Sheet.Range('A7').Value2 = 'Scroll right for model metrics, issuance time, versions and weights.'
    $Sheet.Range('A7').Font.Italic = $true
    $Sheet.Range('B4').NumberFormat = '@'
    $Sheet.Range('B4').Value2 = 'Latest slate'
    $Sheet.Range('H4').Value2 = 'Champion'
    $Sheet.Range('B4:C4,H4:J4').Interior.Color = $v32Input
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('L4'), '', "'Ensemble Forecast'!A1", [Type]::Missing, 'Single-game forecast')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('P4'), '', "'Forecast Journal'!A1", [Type]::Missing, 'Forecast Journal')

    $Sheet.Range('AK4').Formula2 = '=IFERROR(MATCH("status",V40DailyEnsemble[Row type],0),0)'
    $Sheet.Range('AL4').Formula2 = '=IF($AK$4,INDEX(V40DailyEnsemble[NBA Eastern date],$AK$4),MAX(V40DailyEnsemble[NBA Eastern date]))'
    $Sheet.Range('AM4').Formula2 = '=IFERROR(IF($B$4="Latest slate",$AL$4,DATE(VALUE(LEFT($B$4,4)),VALUE(MID($B$4,6,2)),VALUE(RIGHT($B$4,2)))),0)'
    $Sheet.Range('AN4').Formula2 = '=COUNTIFS(V40DailyEnsemble[NBA Eastern date],$AM$4,V40DailyEnsemble[Row type],"game")'
    $Sheet.Range('AO4').Formula2 = '=AND($AK$4>0,$AM$4=$AL$4)'
    $Sheet.Range('AP5').Formula2 = '=LET(dates,FILTER(V40DailyEnsemble[NBA Eastern date],ISNUMBER(V40DailyEnsemble[NBA Eastern date]),""),VSTACK("Latest slate",IF(COUNT(dates)=0,"",TEXT(SORT(UNIQUE(dates),1,-1),"yyyy-mm-dd"))))'
    $null = $Book.Names.Add('V40DailyDates', '=''Daily Ensemble Forecasts''!$AP$5#')
    Add-V32List ($Sheet.Range('B4')) '=V40DailyDates' 'Choose the latest slate or a saved NBA Eastern date.'
    Add-V32List ($Sheet.Range('H4')) ($v40DailyDetails -join ',') 'Changes the metrics in columns U to X.'
    $Sheet.Range('AK:AP').EntireColumn.Hidden = $true

    $savedStatus = if ($Private) { 'Issued history' } else { 'Demo' }
    $savedMessage = if ($Private) { 'Saved pregame forecasts.' } else { 'Fictional pregame forecasts.' }
    $Sheet.Range('B5').Formula2 = '=IF($AM$4=0,"",$AM$4)'
    $Sheet.Range('F5').Formula2 = '=IF($AM$4=0,"",IF($AO$4,PROPER(SUBSTITUTE(INDEX(V40DailyEnsemble[Status],$AK$4),"_"," ")),"{0}"))' -f $savedStatus
    $Sheet.Range('L5').Formula2 = '=LET(observed,MAX(FILTER(V40DailyEnsemble[Box scores through],V40DailyEnsemble[NBA Eastern date]=$AM$4,0)),IF(observed=0,"",observed))'
    $Sheet.Range('R5').Formula2 = '=LET(observed,MAX(FILTER(V40DailyEnsemble[Schedule read Poland],V40DailyEnsemble[NBA Eastern date]=$AM$4,0)),IF(observed=0,"",observed))'
    $Sheet.Range('A6').Formula2 = '=IF($AM$4=0,"Run Daily Update to load a slate.",$AN$4&IF($AN$4=1," game. "," games. ")&IF($AO$4,INDEX(V40DailyEnsemble[Details],$AK$4),"{0}"))' -f $savedMessage
    $Sheet.Range('B5,L5').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('R5').NumberFormat = 'dd.mm.yyyy hh:mm'
    $Sheet.Range('F5:H5').Interior.Color = $v32Pale
    Add-V32Rule ($Sheet.Range('F5:H5')) '=OR($F$5="Stale",$F$5="Error")' $v32Red
    Add-V32Rule ($Sheet.Range('F5:H5')) '=$F$5="Fallback"' 0xD6EDFC

    Set-V32Band ($Sheet.Range('A9:E9')) 'Schedule'
    Set-V32Band ($Sheet.Range('F9:J9')) 'Ensemble'
    $blocks = @('K9:L9','M9:N9','O9:P9','Q9:R9','S9:T9')
    for ($i = 0; $i -lt $blocks.Count; $i++) {
        Set-V32Band ($Sheet.Range($blocks[$i])) $v40DailyDetails[$i]
    }
    Set-V32Band ($Sheet.Range('U9:X9')) 'Selected model metrics'
    $Sheet.Range('U9').Formula2 = '=$H$4&" metrics"'
    Set-V32Band ($Sheet.Range('Y9:AI9')) 'Forecast source, versions and weights'
    $core = @('NBA Eastern date','Tipoff Poland','Away','Home','Status',
        'Ensemble Home','Ensemble Away','Ensemble Margin','Ensemble Total','Ensemble Home win')
    foreach ($model in $v40DailyModels) { $core += @("$model Home","$model Away") }
    $provenance = @('Issued Poland','Schedule read Poland','Box scores through','Box scores read Poland',
        'Champion Version','Ensemble Version','Fusion method','Margin weights','Total weights','Fixture ID','Details')
    $heads = @('NBA Eastern','Tipoff Poland','Away','Home','Status','Home','Away','Margin','Total','Home win')
    foreach ($model in $v40DailyModels) { $heads += @('Home','Away') }
    Set-V32Values ($Sheet.Range('A10')) ($heads + @('Margin','Total','Home win','Model version') + $provenance) -Across
    Set-V32Header ($Sheet.Range('A10:AI10'))
    $Sheet.Range('A10:AI10').RowHeight = 29
    $Sheet.Range('A10:W10').HorizontalAlignment = -4108
    $Sheet.Range('F9:J10').Interior.Color = 0x4C6511

    Set-V40DailySpill ($Sheet.Range('A11')) $core
    Set-V40DailySpill ($Sheet.Range('Y11')) $provenance
    $selected = foreach ($metric in @('Margin','Total','Home win','Version')) {
        $inputs = ((@($v40DailyModels) + 'Ensemble') | ForEach-Object {
            'IF(V40DailyEnsemble[{0} {1}]="","",V40DailyEnsemble[{0} {1}])' -f $_,$metric
        }) -join ','
        'CHOOSE(model,{0})' -f $inputs
    }
    $choices = ($v40DailyDetails | ForEach-Object { '"' + $_ + '"' }) -join ','
    $Sheet.Range('U11').Formula2 = '=LET(model,MATCH($H$4,{{{0}}},0),FILTER(HSTACK({1}),(V40DailyEnsemble[Row type]="game")*(V40DailyEnsemble[NBA Eastern date]=$AM$4),""))' -f $choices,($selected -join ',')

    $Sheet.Range('A11:A42,AA11:AA42').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B11:B42,Y11:Z42,AB11:AB42').NumberFormat = 'dd.mm.yyyy hh:mm'
    $Sheet.Range('F11:I42,K11:V42').NumberFormat = '0.0'
    $Sheet.Range('H11:H42,U11:U42').NumberFormat = '+0.0;-0.0;0.0'
    $Sheet.Range('J11:J42,W11:W42').NumberFormat = '0.0%'
    $Sheet.Range('C11:E42').HorizontalAlignment = -4108
    $Sheet.Range('F11:J42').Font.Bold = $true
    Add-V32Rule ($Sheet.Range('F11:J42')) '=$A11<>""' 0xE2F0D8
    foreach ($area in @('A11:E42','K11:AI42')) {
        Add-V32Rule ($Sheet.Range($area)) '=AND($A11<>"",MOD(ROW(),2)=0)' 0xF9F6F2
    }
    Add-V32Rule ($Sheet.Range('E11:E42')) '=$E11="Fallback"' 0xD6EDFC
}

function Set-V40JournalSummaryView($Summary, $Detail) {
    Set-V32Banner $Summary 'Forecast Journal' 'One pregame Champion forecast per fixture. Open the detail tab for all saved forecasts.' 'P'
    $null = $Summary.Hyperlinks.Add($Summary.Range('A3'), '', "'Forecast Journal Detail'!A1", [Type]::Missing, 'All saved forecasts')
    $Detail.Range('A1').Value2 = '  Forecast Journal Detail'
    $null = $Detail.Hyperlinks.Add($Detail.Range('A3'), '', "'Forecast Journal'!A1", [Type]::Missing, 'One row per fixture')
    $widths = @(13,9,9,13,13,15,12,12,21,13,14,13,29,25,17,19)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Summary.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    Set-V32Header ($Summary.ListObjects.Item('V40JournalSummary').HeaderRowRange)
    $Summary.Range('A5:P5').RowHeight = 37
    $Summary.Range('A:A').NumberFormat = 'yyyy-mm-dd'
    $Summary.Range('D:E,K:L').NumberFormat = '0.0'
    $Summary.Range('F:F').NumberFormat = '0.0%'
    Add-V32Rule ($Summary.Range('A6:L4000')) '=AND($G6<>"",$J6=1)' 0xE2F0D8
    Add-V32Rule ($Summary.Range('I6:I4000')) '=$I6="conflict"' $v32Red
}
