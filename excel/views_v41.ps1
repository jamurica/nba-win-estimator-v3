# v4.1 market totals: sheet layouts. Dot-source after queries_v41.ps1.

$v41Amber = 0xD6EDFC
$v41Grey = 0xE6E6E6
$v41Stripe = 0xF9F6F2
$v41DailyMarket = @(
    @{Header='Line'; Column='Line'; Format='0.0'},
    @{Header='Edge'; Column='Edge'; Format='+0.0;-0.0;0.0'},
    @{Header='P(over)'; Column='P over'; Format='0.0%'},
    @{Header='Side'; Column='Side'},
    @{Header='EV'; Column='EV'; Format='+0.0%;-0.0%;0.0%'},
    @{Header='Min odds'; Column='Min odds'; Format='0.00'},
    @{Header='Fair line'; Column='Fair line'; Format='0.0'},
    @{Header='Range (5 models)'; Column='Model range'; Format='0.0'},
    @{Header='Agree (n/5)'; Column='Agree'; Agree=$true},
    @{Header='Tier'; Column='Tier'},
    @{Header='Result'; Column='Result'},
    @{Header='Signal status'; Column='Signal status'}
)

function Set-V41Font($Range) {
    $Range.Font.Name = 'Aptos'
    $Range.Font.Color = $v32Navy
    $Range.VerticalAlignment = -4108
}

function Add-V41Decimal($Range, [double]$Minimum, [double]$Maximum, [string]$Message) {
    $Range.Validation.Delete()
    $Range.Validation.Add(2, 1, 1, $Minimum, $Maximum)
    $Range.Validation.IgnoreBlank = $true
    $Range.Validation.ShowError = $true
    $Range.Validation.ErrorMessage = $Message
}

function Add-V41TierRules($Range, [string]$Cell) {
    Add-V32Rule $Range ('={0}="A"' -f $Cell) $v32Input
    Add-V32Rule $Range ('={0}="B"' -f $Cell) $v41Amber
    Add-V32Rule $Range ('={0}="PASS"' -f $Cell) $v41Grey
}

function Add-V41ResultRules($Range, [string]$Cell) {
    Add-V32Rule $Range ('={0}="WIN"' -f $Cell) $v32Input
    Add-V32Rule $Range ('={0}="LOSS"' -f $Cell) $v32Red
    Add-V32Rule $Range ('={0}="PUSH"' -f $Cell) $v41Grey
}

function Get-V41MarketStatus($Revision) {
    if ($Revision.late -eq 'Yes') { return 'Late line stored (r{0})' -f $Revision.revision }
    $status = 'Stored r{0}: {1}' -f $Revision.revision,$Revision.tier
    if ($Revision['result']) { $status += ', ' + $Revision['result'] }
    return $status
}

function Set-V41MarketLinesView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Type the main total line for upcoming games. Save and close Excel, then run Import Market Lines.' }
                else { 'Fictional lines for the demo fixtures. The private workbook lists the games of the current and next NBA dates here.' }
    Set-V32Banner $Sheet 'Market Lines' $subtitle 'I'
    $Sheet.Range('A3:I3').Merge()
    $Sheet.Range('A3:I3').WrapText = $true
    $Sheet.Range('A3:I3').RowHeight = 32
    $Sheet.Range('A3').Value2 = if ($Private) { 'No upcoming fixtures yet. Daily Update lists the games of the current and next NBA dates here.' }
                                else { 'Each changed line becomes a new revision when imported. Amber lines are not imported yet.' }
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Market Journal'!A1", [Type]::Missing, 'Market Journal')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Market Evaluation'!A1", [Type]::Missing, 'Market Evaluation')
    Set-V32Values ($Sheet.Range('A5')) $v41MarketHeaders -Across
    $table = $Sheet.ListObjects.Add(1, $Sheet.Range('A5:J6'), [Type]::Missing, 1)
    $table.Name = 'V41MarketLines'
    $table.TableStyle = 'TableStyleMedium2'
    Set-V32Header $table.HeaderRowRange
    $widths = @(19,12,8,8,12,30,17,11,44)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    $Sheet.Range('J:J').EntireColumn.Hidden = $true
    # Text formats come first so that Excel stores identities and timestamps as typed.
    Format-V41MarketLines $Sheet $table
    if (!$Private) {
        $shown = Get-V41DemoRevisions | Group-Object { $_.fixture_id } | ForEach-Object {
            $_.Group | Sort-Object { $_.revision } | Select-Object -Last 1
        } | Sort-Object { $_.tipoff },{ $_.fixture_id }
        $first = $true
        foreach ($revision in $shown) {
            if ($first) { $row = $table.ListRows.Item(1).Range; $first = $false }
            else { $row = $table.ListRows.Add().Range }
            $row.Cells.Item(1,1).Resize(1,4).NumberFormat = '@'
            $row.Cells.Item(1,6).NumberFormat = '@'
            $row.Cells.Item(1,9).Resize(1,2).NumberFormat = '@'
            Set-V32Values ($row.Cells.Item(1,1)) @($revision.fixture_id,$revision.game_date,$revision.away_team_id,
                $revision.home_team_id) -Across
            $row.Cells.Item(1,5).Value2 = [double]$revision.line
            $row.Cells.Item(1,6).Value2 = $revision.notes
            $tipoff = [datetime]::ParseExact((ConvertTo-V41DemoPoland $revision.tipoff), "yyyy-MM-dd'T'HH:mm:ss",
                [Globalization.CultureInfo]::InvariantCulture)
            # Windows PowerShell cannot pass a method's numeric result to a COM property without an explicit cast.
            $row.Cells.Item(1,7).Value2 = [double]$tipoff.ToOADate()
            $row.Cells.Item(1,8).Value2 = [double]$revision.line
            $row.Cells.Item(1,9).Value2 = [string](Get-V41MarketStatus $revision)
            $row.Cells.Item(1,10).Value2 = $revision.tipoff
        }
    }
    Format-V41MarketLines $Sheet $table
    Add-V32Rule ($Sheet.Range('E6:E2000')) '=AND($E6<>"",OR($H6="",$E6<>$H6))' $v41Amber
    Add-V32Rule ($Sheet.Range('I6:I2000')) '=LEFT($I6,6)="Issue:"' $v32Red
    Protect-V32Results $Sheet
}

function Set-V41JournalView($Sheet) {
    Set-V32Banner $Sheet 'Market Journal' 'Every stored line revision with its frozen signal and settlement, newest first. Rows are never edited.' 'P'
    $Sheet.Range('A3:P3').Merge()
    $Sheet.Range('A3:P3').WrapText = $true
    $Sheet.Range('A3:P3').RowHeight = 32
    $Sheet.Range('A3').Value2 = 'Times are import times in Poland, not bookmaker quote times. Late lines are kept but never evaluated, and only one revision per fixture enters Market Evaluation.'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Market Lines'!A1", [Type]::Missing, 'Market Lines')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Market Evaluation'!A1", [Type]::Missing, 'Market Evaluation')
    $Sheet.Range('A:AJ').ColumnWidth = 10
    $Sheet.Range('B:B,F:F,AE:AE').ColumnWidth = 16
    $Sheet.Range('C:D,H:H,Q:Q').ColumnWidth = 8
    $Sheet.Range('X:X,AC:AD').ColumnWidth = 30
    $Sheet.Range('AF:AG').ColumnWidth = 24
    $Sheet.Range('AI:AI').ColumnWidth = 19
    Set-V32Header ($Sheet.ListObjects.Item('V41MarketJournal').HeaderRowRange)
    $Sheet.Range('A5:AJ5').RowHeight = 33
    $Sheet.Range('A:A').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B:B,F:F,AE:AE').NumberFormat = 'dd.mm.yyyy hh:mm'
    $Sheet.Range('I:I,L:L,T:U').NumberFormat = '0.0'
    $Sheet.Range('M:M').NumberFormat = '+0.0;-0.0;0.0'
    $Sheet.Range('N:P').NumberFormat = '0.0%'
    $Sheet.Range('R:R').NumberFormat = '+0.0%;-0.0%;0.0%'
    $Sheet.Range('J:K,S:S').NumberFormat = '0.00'
    $Sheet.Range('AA:AA').NumberFormat = '+0.00;-0.00;0.00'
    Add-V41TierRules ($Sheet.Range('W6:W100000')) '$W6'
    Add-V41ResultRules ($Sheet.Range('Z6:Z100000')) '$Z6'
    Add-V32Rule ($Sheet.Range('H6:H100000')) '=$H6="Yes"' $v32Red
    $Sheet.Range('AJ:AJ').EntireColumn.Hidden = $true
}

function Set-V41EvaluationView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Prospective results of manual total lines by tier and window. Tiers are hypotheses; read every rate with its settled count.' }
                else { 'Fictional market evaluation. Counts this small say nothing about the tiers.' }
    Set-V32Banner $Sheet 'Market Evaluation' $subtitle 'P'
    $Sheet.Range('A3:P3').Merge()
    $Sheet.Range('A3:P3').WrapText = $true
    $Sheet.Range('A3:P3').RowHeight = 32
    $Sheet.Range('A3').Formula2 = '=IF(SUM(V41MarketEvaluation[Settled])=0,"No settled market lines yet. Enter lines in Market Lines and run Import Market Lines.","Hit rates show Wilson 95% intervals. ROI divides profit by wins plus losses; a push returns the stake. Calibration appears from 100 settled lines.")'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Market Journal'!A1", [Type]::Missing, 'Market Journal')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Market Evaluation'!AG5", [Type]::Missing, 'P(over) calibration')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F4'), '', "'Market Evaluation'!AO5", [Type]::Missing, 'Total PIT')
    Set-V32Band ($Sheet.Range('A5:H5')) 'Window and line counts'
    Set-V32Band ($Sheet.Range('I5:Q5')) 'Settled results at recorded odds'
    Set-V32Band ($Sheet.Range('R5:X5')) 'Total points vs final'
    Set-V32Band ($Sheet.Range('Y5:AC5')) 'P(over) vs 50% baseline'
    Set-V32Band ($Sheet.Range('AD5:AE5')) 'Sample'
    Set-V32Band ($Sheet.Range('AG5:AM5')) 'P(over) calibration, from 100 settled'
    Set-V32Band ($Sheet.Range('AO5:AZ5')) 'Retrospective ensemble total PIT (report only)'
    $Sheet.Range('A:AZ').ColumnWidth = 10
    $Sheet.Range('A:B').ColumnWidth = 11
    $Sheet.Range('AD:AD').ColumnWidth = 46
    $Sheet.Range('AE:AE,AM:AM').ColumnWidth = 24
    $Sheet.Range('AF:AF,AN:AN').ColumnWidth = 3
    $Sheet.Range('AO:AP').ColumnWidth = 24
    foreach ($name in @('V41MarketEvaluation','V41MarketCalibration','V41TotalCalibration')) {
        Set-V32Header ($Sheet.ListObjects.Item($name).HeaderRowRange)
    }
    $Sheet.Range('A6:AZ6').RowHeight = 45
    $Sheet.Range('L:N,P:P,AH:AI,AK:AL,AV:AW,AY:AZ').NumberFormat = '0.0%'
    $Sheet.Range('O:O,U:U,X:X,AX:AX').NumberFormat = '+0.00;-0.00;0.00'
    $Sheet.Range('Q:Q,S:T,V:W').NumberFormat = '0.00'
    $Sheet.Range('Z:AC').NumberFormat = '0.000'
    $Sheet.Range('AS:AT').NumberFormat = '0.0'
    Add-V32Rule ($Sheet.Range('D7:D500')) '=AND(ISNUMBER($D7),$D7<30)' $v41Amber
    Add-V32Rule ($Sheet.Range('B7:B500')) '=$B7="A"' $v32Input
    Add-V32Rule ($Sheet.Range('B7:B500')) '=$B7="B"' $v41Amber
}

function Set-V41DailyMarketView($Sheet) {
    foreach ($cell in @('BB11')) {
        if ($Sheet.Range($cell).HasFormula) { $null = $Sheet.Range($cell).ClearContents() }
    }
    $area = $Sheet.Range('BB1:BM45')
    $area.UnMerge()
    $null = $area.Clear()
    Set-V41Font $area
    $widths = @(8,8,9,8,8,9,9,10,9,7,8,34)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item(54 + $i).ColumnWidth = $widths[$i] }
    foreach ($row in 7,8) {
        $note = $Sheet.Range("BB${row}:BM${row}")
        $note.Merge()
        $note.WrapText = $true
        $note.Font.Italic = $true
    }
    $Sheet.Range('BB7').Value2 = 'Lines come from Market Lines through Import Market Lines. EV assumes the default odds on both sides; a push returns the stake.'
    $Sheet.Range('BB8').Value2 = 'Tiers are hypotheses under prospective evaluation. Range covers the Champion and M1-M4 totals; Agree counts those on the chosen side.'
    Set-V32Band ($Sheet.Range('BB9:BM9')) 'Market total (O/U)'
    Set-V32Values ($Sheet.Range('BB10')) @($v41DailyMarket | ForEach-Object { $_.Header }) -Across
    Set-V32Header ($Sheet.Range('BB10:BM10'))
    $Sheet.Range('BB10:BM10').RowHeight = 29
    $Sheet.Range('BB10:BL10').HorizontalAlignment = -4108
    # Each market value is matched to the fixture IDs of the provenance spill, so rows always align.
    $parts = foreach ($item in $v41DailyMarket) {
        $lookup = 'XLOOKUP(ids,V41DailySignals[Fixture ID],IF(V41DailySignals[{0}]="","",V41DailySignals[{0}]),"")' -f $item.Column
        if ($item.ContainsKey('Agree')) { 'LET(n,{0},IF(n="","",n&"/5"))' -f $lookup } else { $lookup }
    }
    $Sheet.Range('BB11').Formula2 = '=IFERROR(LET(ids,CHOOSECOLS($AJ$11#,10),HSTACK({0})),"")' -f ($parts -join ',')
    for ($i = 0; $i -lt $v41DailyMarket.Count; $i++) {
        if ($v41DailyMarket[$i].ContainsKey('Format')) {
            $Sheet.Cells.Item(11, 54 + $i).Resize(32, 1).NumberFormat = $v41DailyMarket[$i].Format
        }
    }
    $Sheet.Range('BB11:BL42').HorizontalAlignment = -4108
    $Sheet.Range('BB11:BB42,BK11:BK42').Font.Bold = $true
    foreach ($span in @('BB11:BJ42','BM11:BM42')) {
        Add-V32Rule ($Sheet.Range($span)) '=AND($A11<>"",MOD(ROW(),2)=0)' $v41Stripe
    }
    Add-V41TierRules ($Sheet.Range('BK11:BK42')) '$BK11'
    Add-V41ResultRules ($Sheet.Range('BL11:BL42')) '$BL11'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('U4'), '', "'Daily Ensemble Forecasts'!BB9", [Type]::Missing, 'Market lines')
}

function Get-V41Signal([string]$Column) {
    return 'IF($N$31="","",LET(v,XLOOKUP($N$31,V41DailySignals[Fixture ID],V41DailySignals[{0}],""),IF(v="","",v)))' -f $Column
}

function Set-V41ForecastMarketView($Sheet) {
    if ($Sheet.Range('A40').HasFormula) { $null = $Sheet.Range('A40').ClearContents() }
    $area = $Sheet.Range('A31:L46')
    $area.UnMerge()
    $null = $area.Clear()
    $null = $Sheet.Range('N31').Clear()
    Set-V41Font $area
    $Sheet.Range('N31').Formula2 = '=IF($N$16<>"",INDEX(V40Slate[Fixture ID],$N$16),IF($N$11<>"",INDEX(V40Slate[Fixture ID],$N$11),""))'
    Set-V32Band ($Sheet.Range('A31:L31')) 'Market total (O/U)'
    $layout = @(
        @{Row=32; Cells=@(
            @('A','Market line','B','B','Line','0.0'), @('C','Odds','D','D','Odds','0.00'),
            @('E','Recorded (PL)','F','G','Recorded Poland','dd.mm.yyyy hh:mm'),
            @('H','Paired forecast (PL)','I','J','Paired forecast Poland','dd.mm.yyyy hh:mm'),
            @('K','Revision','L','L','Revision','0'))},
        @{Row=33; Cells=@(
            @('A','Edge','B','B','Edge','+0.0;-0.0;0.0'), @('C','P(over)','D','D','P over','0.0%'),
            @('E','P(under)','F','F','P under','0.0%'), @('G','P(push)','H','H','P push','0.0%'),
            @('I','Fair line','J','J','Fair line','0.0'), @('K','Side','L','L','Side',''))},
        @{Row=34; Cells=@(
            @('A','EV','B','B','EV','+0.0%;-0.0%;0.0%'), @('C','Min odds','D','D','Min odds','0.00'),
            @('E','Range (5 models)','F','F','Model range','0.0'), @('G','Agree (n/5)','H','H','Agree',''),
            @('I','Tier','J','J','Tier',''), @('K','Result','L','L','Result',''))},
        @{Row=35; Cells=@(
            @('A','Tier reason','B','F','Tier reason',''), @('G','Signal status','H','L','Signal status',''))},
        @{Row=36; Cells=@(
            @('A','Weighted components','B','F','Weighted components',''),
            @('G','Component P(over)','H','L','Component P over',''))}
    )
    foreach ($line in $layout) {
        $row = $line.Row
        $Sheet.Range("A${row}:L${row}").RowHeight = 24
        foreach ($cell in $line.Cells) {
            $label, $text, $first, $last, $column, $format = $cell
            $Sheet.Range("$label$row").Value2 = $text
            $Sheet.Range("$label$row").Font.Bold = $true
            $value = $Sheet.Range("$first${row}:$last$row")
            if ($first -ne $last) { $value.Merge() }
            $value.Interior.Color = $v32Pale
            $value.HorizontalAlignment = -4131
            $formula = Get-V41Signal $column
            if ($column -eq 'Agree') { $formula = $formula.Replace('IF(v="","",v)', 'IF(v="","",v&"/5")') }
            $Sheet.Range("$first$row").Formula2 = '=' + $formula
            if ($format) { $value.NumberFormat = $format }
        }
    }
    Add-V41TierRules ($Sheet.Range('J34')) '$J$34'
    Add-V41ResultRules ($Sheet.Range('L34')) '$L$34'
    $Sheet.Range('A37:L37').Merge()
    $Sheet.Range('A37').Value2 = 'EV assumes the default odds on both sides. Tiers are hypotheses under prospective evaluation, not advice.'
    $Sheet.Range('A37').Font.Italic = $true
    Set-V32Band ($Sheet.Range('A38:G38')) 'Alternative lines around the fair line (display only)'
    Set-V32Values ($Sheet.Range('A39')) @('Line','P(over)','P(under)','P(push)','Min odds over','Min odds under','Note') -Across
    Set-V32Header ($Sheet.Range('A39:G39'))
    $Sheet.Range('A39:G39').HorizontalAlignment = -4108
    $Sheet.Range('A40').Formula2 = '=IF($N$31="","",IFERROR(FILTER(HSTACK(V41MarketLadder[Line],V41MarketLadder[P over],V41MarketLadder[P under],V41MarketLadder[P push],V41MarketLadder[Min odds over],V41MarketLadder[Min odds under],IF(V41MarketLadder[Line]=V41MarketLadder[Market line],"Market line",IF(V41MarketLadder[Offset]=0,"Fair line, rounded",""))),V41MarketLadder[Fixture ID]=$N$31),""))'
    $Sheet.Range('A40:A46').NumberFormat = '0.0'
    $Sheet.Range('B40:D46').NumberFormat = '0.0%'
    $Sheet.Range('E40:F46').NumberFormat = '0.00'
    $Sheet.Range('A40:F46').HorizontalAlignment = -4108
    Add-V32Rule ($Sheet.Range('A40:G46')) '=$G40="Market line"' $v32Input
    Add-V32Rule ($Sheet.Range('A40:G46')) '=$G40="Fair line, rounded"' $v32Pale
}

function Set-V41Navigation($Book, [bool]$Private) {
    $control = $Book.Worksheets.Item('Control Panel')
    Set-V32Band ($control.Range('J19:R19')) 'Market totals (O/U)'
    $settings = @(
        @('Default O/U odds','V41DefaultOdds',1.85,'0.00',1.01,10,'Decimal odds assumed for both sides of each new line.',
          'Enter decimal odds from 1.01 to 10.'),
        @('Tier A minimum EV','V41TierAEv',0.05,'0.0%',0,0.99,'Expected value per unit stake for tier A.',
          'Enter a percentage from 0% to 99%.'),
        @('Tier B minimum EV','V41TierBEv',0.02,'0.0%',0,0.99,'Expected value per unit stake for tier B, at most tier A.',
          'Enter a percentage from 0% to 99%, at most the tier A value.'),
        @('Tier A maximum model range','V41TierMaxRange',15,'0.0',0,60,'Largest Champion and M1-M4 total spread in points.',
          'Enter a number of points from 0 to 60.')
    )
    for ($i = 0; $i -lt $settings.Count; $i++) {
        $row = $i + 20
        $label, $name, $default, $format, $minimum, $maximum, $help, $message = $settings[$i]
        $control.Range("J${row}:M${row}").Merge()
        $control.Range("J$row").Value2 = $label
        $value = $control.Range("N$row")
        $value.NumberFormat = $format
        $value.Value2 = [double]$default
        $value.Interior.Color = $v32Input
        $value.HorizontalAlignment = -4108
        $null = $Book.Names.Add($name, ('=''Control Panel''!$N${0}' -f $row))
        Add-V41Decimal $value $minimum $maximum $message
        $control.Range("O${row}:R${row}").Merge()
        $control.Range("O${row}:R${row}").WrapText = $true
        $control.Range("O$row").Value2 = $help
    }
    $control.Range('J24:R24').Merge()
    $control.Range('J24').Value2 = '14  Import Market Lines records the lines typed in Market Lines. Daily Update imports them too.'
    $null = $control.Hyperlinks.Add($control.Range('J25'), '', "'Market Lines'!A1", [Type]::Missing, 'Market Lines')
    $null = $control.Hyperlinks.Add($control.Range('L25'), '', "'Market Journal'!A1", [Type]::Missing, 'Market Journal')
    $null = $control.Hyperlinks.Add($control.Range('N25'), '', "'Market Evaluation'!A1", [Type]::Missing, 'Market Evaluation')
    $items = @('Market Lines Recorded','Market Line Issues','Settled Market Lines')
    for ($i = 0; $i -lt $items.Count; $i++) {
        $row = $i + 26
        $control.Range("J${row}:M${row}").Merge()
        $control.Range("N${row}:R${row}").Merge()
        $control.Range("J$row").Value2 = $items[$i]
        $control.Range("N$row").Formula2 = '=IF(COUNTIF(V32ControlStatus[Item],J{0})=0,"",INDEX(V32ControlStatus[Value],MATCH(J{0},V32ControlStatus[Item],0)))' -f $row
        $control.Range("N${row}:R${row}").Interior.Color = $v32Pale
    }
    Add-V32Rule ($control.Range('N27:R27')) '=AND(ISNUMBER($N$27),$N$27>0)' $v32Red
    $null = Add-V41InputWindowSetting $Book
    $guide = $Book.Worksheets.Item('Guide')
    Set-V32Band ($guide.Range('A29:H29')) 'Market totals (O/U)'
    $guide.Range('A30:H30').Merge()
    $guide.Range('A31:H31').Merge()
    $guide.Range('A30:H31').WrapText = $true
    $guide.Range('A30:H31').RowHeight = 30
    $guide.Range('A30').Value2 = '  Type the main total line in Market Lines, save and close Excel, then run Import Market Lines or Daily Update. Each changed line is stored as a new revision.'
    $guide.Range('A31').Value2 = if ($Private) { '  Daily Ensemble Forecasts shows edge, P(over), EV, tier and result from column BB. Market Evaluation reports settled lines by tier; tiers are hypotheses.' }
                               else { '  Market Lines, Market Journal and Market Evaluation contain fictional lines in this workbook.' }
    $change = $Book.Worksheets.Item('Changelog')
    Set-V32Band ($change.Range('A18:H18')) 'v4.1'
    $change.Range('A19:H19').Merge()
    $change.Range('A19:H19').WrapText = $true
    $change.Range('A19:H19').RowHeight = 33
    $change.Range('A19').Value2 = '  Added manual market total lines, over/under probabilities, expected value, provisional tiers and prospective market evaluation.'
}

# A v4.2-layout workbook carried the Q1 sheets, queries and names that now belong to the Q1 Points Estimator.
$v41LegacyQ1Sheets = @('Q1 Inputs','Q1 Forecasts','Q1 Scenarios','Q1 Journal','Q1 Evaluation','Q1 Sources')
$v41LegacyQ1Queries = @('V42Q1Forecasts','V42Q1Scenarios','V42Q1Ladder','V42Q1CorePlayers','V42Q1Journal',
    'V42Q1PointEvaluation','V42Q1MarketEvaluation','V42Q1Results')

function Reset-V41Block($Sheet, [string]$Address, [string]$Blank) {
    # Untouched cells of the same sheet supply the original empty formats; Copy does not use the clipboard.
    $block = $Sheet.Range($Address)
    $null = $block.Hyperlinks.Delete()
    $null = $block.FormatConditions.Delete()
    $block.Validation.Delete()
    $null = $block.UnMerge()
    $null = $Sheet.Range($Blank).Copy($block)
    $block.EntireRow.UseStandardHeight = $true
}

function Remove-V41LegacyQ1($Book) {
    # Returns the v4.2 layout to v4.1: the Q1 Points Estimator workbook now holds these parts.
    foreach ($name in $v41LegacyQ1Sheets) { $Book.Worksheets.Item($name).Delete() }
    $connections = @(foreach ($connection in $Book.Connections) {
        $text = ''
        try { $text = [string]$connection.OLEDBConnection.Connection } catch { $text = '' }
        foreach ($name in $v41LegacyQ1Queries) {
            if ($text.Contains('Location=' + $name + ';')) { $connection; break }
        }
    })
    foreach ($connection in $connections) { $connection.Delete() }
    foreach ($name in $v41LegacyQ1Queries) { $Book.Queries.Item($name).Delete() }
    foreach ($name in @($Book.Names | Where-Object { $_.Name -like 'V42*' })) { $name.Delete() }
    $control = $Book.Worksheets.Item('Control Panel')
    $block = $control.Range('T4:AB30')
    $null = $block.Hyperlinks.Delete()
    $null = $block.FormatConditions.Delete()
    $block.Validation.Delete()
    $null = $block.UnMerge()
    $null = $control.Range('AD4:AL30').Copy($block)
    $control.Range('S:AB').EntireColumn.UseStandardWidth = $true
    $control.Range('A13:A15').EntireRow.UseStandardHeight = $true
    # Row 17 is a v3.2 settings row; the Q1 status band had lowered it.
    $control.Range('A17').RowHeight = 28
    Reset-V41Block ($Book.Worksheets.Item('Guide')) 'A33:H36' 'A40:H43'
    Reset-V41Block ($Book.Worksheets.Item('Changelog')) 'A21:H22' 'A30:H31'
    $sheets = @($Book.Worksheets | ForEach-Object { $_.Name })
    $left = @($Book.Names | Where-Object { $_.Name -like 'V42*' }).Count + @($sheets | Where-Object { $_ -like 'Q1 *' }).Count
    if ($left -or $Book.Queries.Count -ne 25 -or $Book.Worksheets.Count -ne 29 -or $Book.Connections.Count -ne 25) {
        throw 'The v4.2 Q1 parts could not be removed cleanly.'
    }
}
