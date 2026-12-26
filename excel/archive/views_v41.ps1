# v4.1 market totals: sheet layouts. Dot-source after queries_v41.ps1.

$v41Amber = 0xD6EDFC
$v41Grey = 0xE6E6E6
$v41Stripe = 0xF9F6F2
# The signal status of a line paired with a forecast built on stale team box scores (freshness.STALE).
$v41Stale = 'Stale team box scores'
# Columns BB:BS of Daily Ensemble Forecasts. Tier and Result keep their own colour rules.
$v41DailyMarket = @(
    @{Header='Line'; Column='Line'; Format='0.0'; Width=8},
    @{Header='Edge'; Column='Edge'; Format='+0.0;-0.0;0.0'; Width=8},
    @{Header='Edge vs fair'; Column='Edge vs fair'; Format='+0.0;-0.0;0.0'; Width=9},
    @{Header='P(over)'; Column='P over'; Format='0.0%'; Width=9},
    @{Header='Side'; Column='Side'; Width=8},
    @{Header='EV'; Column='EV'; Format='+0.0%;-0.0%;0.0%'; Width=8},
    @{Header='EV robust'; Column='EV robust'; Format='+0.0%;-0.0%;0.0%'; Width=9},
    @{Header='Min odds'; Column='Min odds'; Format='0.00'; Width=9},
    @{Header='Fair line'; Column='Fair line'; Format='0.0'; Width=9},
    @{Header='Bias used'; Column='Bias used'; Format='+0.00;-0.00;0.00'; Width=9},
    @{Header='Bias SD'; Column='Bias SD'; Format='0.00'; Width=8},
    @{Header='Range (5 models)'; Column='Model range'; Format='0.0'; Width=10},
    @{Header='Agree (n/5)'; Column='Agree'; Agree=$true; Width=9},
    @{Header='Tier'; Column='Tier'; Tier=$true; Width=7},
    @{Header='Result'; Column='Result'; Result=$true; Width=8},
    @{Header='Signal status'; Column='Signal status'; Status=$true; Width=30},
    @{Header='Pricing method'; Column='Pricing method'; Width=16},
    @{Header='Bias note'; Column='Bias note'; Width=40}
)
$v41DailyFirst = 54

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

function Add-V41FirstRule($Range, [string]$Formula, [int]$Color) {
    # Takes precedence over the rules already on the range, such as row stripes.
    $rule = $Range.FormatConditions.Add(2, [Type]::Missing, $Formula)
    $rule.Interior.Color = $Color
    $rule.SetFirstPriority()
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
                else { 'Fictional lines for the demo fixtures. The private workbook lists the games of the current NBA date here.' }
    Set-V32Banner $Sheet 'Market Lines' $subtitle 'I'
    $Sheet.Range('A3:I3').Merge()
    $Sheet.Range('A3:I3').WrapText = $true
    $Sheet.Range('A3:I3').RowHeight = 32
    $Sheet.Range('A3').Value2 = if ($Private) { 'No upcoming fixtures yet. Daily Update lists the games of the current NBA date here.' }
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
    # Letters follow $v41JournalColumns: AD Tier, AF Pricing method, AH Result, AR Shadow tier, AW the hidden Line ID.
    $Sheet.Range('A:AW').ColumnWidth = 10
    $Sheet.Range('B:B,F:F,AM:AM').ColumnWidth = 16
    $Sheet.Range('C:D,H:H,R:R,AP:AP').ColumnWidth = 8
    $Sheet.Range('AE:AE,AK:AL').ColumnWidth = 30
    $Sheet.Range('AF:AF,AO:AO').ColumnWidth = 16
    $Sheet.Range('AN:AN').ColumnWidth = 40
    $Sheet.Range('AS:AT').ColumnWidth = 24
    $Sheet.Range('AV:AV').ColumnWidth = 19
    Set-V32Header ($Sheet.ListObjects.Item('V41MarketJournal').HeaderRowRange)
    $Sheet.Range('A5:AW5').RowHeight = 33
    $Sheet.Range('A:A').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B:B,F:F,AM:AM').NumberFormat = 'dd.mm.yyyy hh:mm'
    $Sheet.Range('I:I,L:L,V:V,AB:AB').NumberFormat = '0.0'
    $Sheet.Range('M:N').NumberFormat = '+0.0;-0.0;0.0'
    $Sheet.Range('O:Q').NumberFormat = '0.0%'
    $Sheet.Range('S:T,AQ:AQ').NumberFormat = '+0.0%;-0.0%;0.0%'
    $Sheet.Range('J:K,U:U,X:X,AA:AA').NumberFormat = '0.00'
    $Sheet.Range('W:W,Y:Z,AI:AI').NumberFormat = '+0.00;-0.00;0.00'
    Add-V41TierRules ($Sheet.Range('AD6:AD100000')) '$AD6'
    Add-V41TierRules ($Sheet.Range('AR6:AR100000')) '$AR6'
    Add-V41ResultRules ($Sheet.Range('AH6:AH100000')) '$AH6'
    Add-V32Rule ($Sheet.Range('H6:H100000')) '=$H6="Yes"' $v32Red
    Add-V32Rule ($Sheet.Range('AL6:AL100000')) ('=$AL6="{0}"' -f $v41Stale) $v41Amber
    $Sheet.Range('AW:AW').EntireColumn.Hidden = $true
}

function Set-V41EvaluationView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Prospective results of manual total lines by tier and window. Tiers are hypotheses; read every rate with its settled count.' }
                else { 'Fictional market evaluation. Counts this small say nothing about the tiers.' }
    Set-V32Banner $Sheet 'Market Evaluation' $subtitle 'P'
    $Sheet.Range('A3:P3').Merge()
    $Sheet.Range('A3:P3').WrapText = $true
    $Sheet.Range('A3:P3').RowHeight = 45
    $Sheet.Range('A3').Formula2 = '=IF(SUM(V41MarketEvaluation[Settled])=0,"No settled market lines yet. Enter lines in Market Lines and run Import Market Lines.","Hit rates show Wilson 95% intervals. ROI divides profit by wins plus losses; a push returns the stake. As recorded grades each line with the method it was priced with; the method rows compare both methods on the same lines. Stale rows used stale team box scores and stay out of the Fresh rows. Calibration appears from 100 settled lines.")'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Market Journal'!A1", [Type]::Missing, 'Market Journal')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Market Evaluation'!AJ5", [Type]::Missing, 'P(over) calibration')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F4'), '', "'Market Evaluation'!AR5", [Type]::Missing, 'Total PIT')
    # Letters follow $v41EvaluationColumns: A Data, B Method, D Segment, F Settled.
    Set-V32Band ($Sheet.Range('A5:K5')) 'Data, method, window and line counts'
    Set-V32Band ($Sheet.Range('L5:T5')) 'Settled results at recorded odds'
    Set-V32Band ($Sheet.Range('U5:AA5')) 'Total points vs final'
    Set-V32Band ($Sheet.Range('AB5:AF5')) 'P(over) vs 50% baseline'
    Set-V32Band ($Sheet.Range('AG5:AH5')) 'Sample'
    Set-V32Band ($Sheet.Range('AJ5:AP5')) 'P(over) calibration, from 100 settled'
    Set-V32Band ($Sheet.Range('AR5:BC5')) 'Retrospective ensemble total PIT (report only)'
    $Sheet.Range('A:BC').ColumnWidth = 10
    $Sheet.Range('B:B').ColumnWidth = 16
    $Sheet.Range('C:D').ColumnWidth = 11
    $Sheet.Range('AG:AG').ColumnWidth = 46
    $Sheet.Range('AH:AH,AP:AP').ColumnWidth = 24
    $Sheet.Range('AI:AI,AQ:AQ').ColumnWidth = 3
    $Sheet.Range('AR:AS').ColumnWidth = 24
    foreach ($name in @('V41MarketEvaluation','V41MarketCalibration','V41TotalCalibration')) {
        Set-V32Header ($Sheet.ListObjects.Item($name).HeaderRowRange)
    }
    $Sheet.Range('A6:BC6').RowHeight = 45
    $Sheet.Range('O:Q,S:S,AK:AL,AN:AO,AY:AZ,BB:BC').NumberFormat = '0.0%'
    $Sheet.Range('R:R,X:X,AA:AA,BA:BA').NumberFormat = '+0.00;-0.00;0.00'
    $Sheet.Range('T:T,V:W,Y:Z').NumberFormat = '0.00'
    $Sheet.Range('AC:AF').NumberFormat = '0.000'
    $Sheet.Range('AV:AW').NumberFormat = '0.0'
    Add-V32Rule ($Sheet.Range('F7:F500')) '=AND(ISNUMBER($F7),$F7<30)' $v41Amber
    Add-V32Rule ($Sheet.Range('D7:D500')) '=$D7="A"' $v32Input
    Add-V32Rule ($Sheet.Range('D7:D500')) '=$D7="B"' $v41Amber
    Add-V32Rule ($Sheet.Range('A7:A500')) '=$A7="Stale"' $v41Amber
}

function Set-V41DailyMarketView($Sheet) {
    foreach ($cell in @('BB11')) {
        if ($Sheet.Range($cell).HasFormula) { $null = $Sheet.Range($cell).ClearContents() }
    }
    # A workbook saved before robust pricing used BB:BM; the wider clear removes nothing else.
    $area = $Sheet.Range('BB1:BS45')
    $area.UnMerge()
    $null = $area.Clear()
    Set-V41Font $area
    $count = $v41DailyMarket.Count
    $letters = @(for ($i = 0; $i -lt $count; $i++) {
        $Sheet.Cells.Item(1, $v41DailyFirst + $i).Address($false, $false) -replace '\d', ''
    })
    $last = $letters[-1]
    for ($i = 0; $i -lt $count; $i++) { $Sheet.Columns.Item($v41DailyFirst + $i).ColumnWidth = $v41DailyMarket[$i].Width }
    foreach ($row in 7,8) {
        $note = $Sheet.Range("BB${row}:$last$row")
        $note.Merge()
        $note.WrapText = $true
        $note.Font.Italic = $true
    }
    $Sheet.Range('BB7').Value2 = 'Lines come from Market Lines through Import Market Lines. EV averages over the uncertain forecast bias at the default odds; EV robust is the lower EV at the ends of the bias interval and sets the tier.'
    $Sheet.Range('BB8').Value2 = 'Tiers are hypotheses under prospective evaluation. Range covers the Champion and M1-M4 totals; Agree counts those on the chosen side and is shown only.'
    Set-V32Band ($Sheet.Range("BB9:${last}9")) 'Market total (O/U)'
    Set-V32Values ($Sheet.Range('BB10')) @($v41DailyMarket | ForEach-Object { $_.Header }) -Across
    Set-V32Header ($Sheet.Range("BB10:${last}10"))
    $Sheet.Range("BB10:${last}10").RowHeight = 29
    $Sheet.Range("BB10:${last}10").HorizontalAlignment = -4108
    # Each market value is matched to the fixture IDs of the provenance spill, so rows always align.
    $parts = foreach ($item in $v41DailyMarket) {
        $lookup = 'XLOOKUP(ids,V41DailySignals[Fixture ID],IF(V41DailySignals[{0}]="","",V41DailySignals[{0}]),"")' -f $item.Column
        if ($item.ContainsKey('Agree')) { 'LET(n,{0},IF(n="","",n&"/5"))' -f $lookup } else { $lookup }
    }
    $Sheet.Range('BB11').Formula2 = '=IFERROR(LET(ids,CHOOSECOLS($AJ$11#,10),HSTACK({0})),"")' -f ($parts -join ',')
    for ($i = 0; $i -lt $count; $i++) {
        $item = $v41DailyMarket[$i]
        $span = $Sheet.Range(('{0}11:{0}42' -f $letters[$i]))
        if ($item.ContainsKey('Format')) { $span.NumberFormat = $item.Format }
        if ($item.Width -le 10) { $span.HorizontalAlignment = -4108 }
        if ($item.ContainsKey('Tier')) {
            $span.Font.Bold = $true
            Add-V41TierRules $span ('${0}11' -f $letters[$i])
        } elseif ($item.ContainsKey('Result')) {
            Add-V41ResultRules $span ('${0}11' -f $letters[$i])
        } else {
            Add-V32Rule $span '=AND($A11<>"",MOD(ROW(),2)=0)' $v41Stripe
            if ($item.ContainsKey('Status')) { Add-V41FirstRule $span ('=${0}11="{1}"' -f $letters[$i],$v41Stale) $v41Amber }
        }
    }
    $Sheet.Range('BB11:BB42').Font.Bold = $true
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('U4'), '', "'Daily Ensemble Forecasts'!BB9", [Type]::Missing, 'Market lines')
}

function Get-V41Signal([string]$Column) {
    return 'IF($N$31="","",LET(v,XLOOKUP($N$31,V41DailySignals[Fixture ID],V41DailySignals[{0}],""),IF(v="","",v)))' -f $Column
}

function Set-V41ForecastMarketView($Sheet) {
    # A workbook saved before robust pricing has its ladder at A40; the current layout places it at A42.
    foreach ($cell in @('A40','A42')) {
        if ($Sheet.Range($cell).HasFormula) { $null = $Sheet.Range($cell).ClearContents() }
    }
    $area = $Sheet.Range('A31:L49')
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
            @('A','EV robust','B','B','EV robust','+0.0%;-0.0%;0.0%'),
            @('C','Edge vs fair','D','D','Edge vs fair','+0.0;-0.0;0.0'),
            @('E','Bias used','F','F','Bias used','+0.00;-0.00;0.00'), @('G','Bias SD','H','H','Bias SD','0.00'),
            @('I','Pricing method','J','L','Pricing method',''))},
        @{Row=36; Cells=@(
            @('A','Tier reason','B','F','Tier reason',''), @('G','Signal status','H','L','Signal status',''))},
        @{Row=37; Cells=@(
            @('A','Weighted components','B','F','Weighted components',''),
            @('G','Component P(over)','H','L','Component P over',''))},
        @{Row=38; Cells=@(,@('A','Bias note','B','L','Bias note',''))}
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
    $Sheet.Range('B38:L38').WrapText = $true
    $Sheet.Range('A38:L38').RowHeight = 30
    Add-V41FirstRule ($Sheet.Range('H36:L36')) ('=$H$36="{0}"' -f $v41Stale) $v41Amber
    $Sheet.Range('A39:L39').Merge()
    $Sheet.Range('A39:L39').WrapText = $true
    $Sheet.Range('A39:L39').RowHeight = 30
    $Sheet.Range('A39').Value2 = 'EV averages over the uncertain forecast bias at the default odds on both sides. EV robust is the lower EV at the ends of the bias interval and sets the tier. Tiers are hypotheses under prospective evaluation, not advice.'
    $Sheet.Range('A39').Font.Italic = $true
    Set-V32Band ($Sheet.Range('A40:G40')) 'Alternative lines around the fair line (display only)'
    Set-V32Values ($Sheet.Range('A41')) @('Line','P(over)','P(under)','P(push)','Min odds over','Min odds under','Note') -Across
    Set-V32Header ($Sheet.Range('A41:G41'))
    $Sheet.Range('A41:G41').HorizontalAlignment = -4108
    $Sheet.Range('A42').Formula2 = '=IF($N$31="","",IFERROR(FILTER(HSTACK(V41MarketLadder[Line],V41MarketLadder[P over],V41MarketLadder[P under],V41MarketLadder[P push],V41MarketLadder[Min odds over],V41MarketLadder[Min odds under],IF(V41MarketLadder[Line]=V41MarketLadder[Market line],"Market line",IF(V41MarketLadder[Offset]=0,"Fair line, rounded",""))),V41MarketLadder[Fixture ID]=$N$31),""))'
    $Sheet.Range('A42:A48').NumberFormat = '0.0'
    $Sheet.Range('B42:D48').NumberFormat = '0.0%'
    $Sheet.Range('E42:F48').NumberFormat = '0.00'
    $Sheet.Range('A42:F48').HorizontalAlignment = -4108
    Add-V32Rule ($Sheet.Range('A42:G48')) '=$G42="Market line"' $v32Input
    Add-V32Rule ($Sheet.Range('A42:G48')) '=$G42="Fair line, rounded"' $v32Pale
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

function Set-V41RobustSettings($Book, [bool]$Private) {
    # Adds the bias settings and the freshness and stale-line status rows. A workbook that has them keeps its values.
    if (@($Book.Names | Where-Object { $_.Name -ceq 'V41BiasMinGames' }).Count) { return $false }
    $control = $Book.Worksheets.Item('Control Panel')
    $status = @(@(18,'Team Box Score Freshness'), @(29,'Stale Market Lines'))
    foreach ($item in $status) {
        $row, $label = $item
        $control.Range("J${row}:M${row}").Merge()
        $control.Range("N${row}:R${row}").Merge()
        $control.Range("J$row").Value2 = $label
        $control.Range("N$row").Formula2 = '=IF(COUNTIF(V32ControlStatus[Item],J{0})=0,"",INDEX(V32ControlStatus[Value],MATCH(J{0},V32ControlStatus[Item],0)))' -f $row
        $control.Range("N${row}:R${row}").Interior.Color = $v32Pale
        $control.Range("N${row}:R${row}").WrapText = $true
    }
    $control.Range('J18:R18').RowHeight = 32
    Add-V32Rule ($control.Range('N18:R18')) '=LEFT($N$18,5)="Stale"' $v41Amber
    Add-V32Rule ($control.Range('N29:R29')) '=AND(ISNUMBER($N$29),$N$29>0)' $v41Amber
    $settings = @(
        @(30,'Bias minimum games','V41BiasMinGames',30,'0','Settled games of the last 30 NBA dates needed before the current bias enters the estimate.'),
        @(31,'Bias credible level','V41BiasCredibleLevel',0.9,'0%','Width of the bias interval; the lower EV at its ends sets the tier.')
    )
    foreach ($setting in $settings) {
        $row, $label, $name, $default, $format, $help = $setting
        $control.Range("J${row}:M${row}").Merge()
        $control.Range("J$row").Value2 = $label
        $value = $control.Range("N$row")
        $value.NumberFormat = $format
        $value.Value2 = [double]$default
        $value.Interior.Color = $v32Input
        $value.HorizontalAlignment = -4108
        $value.Locked = $false
        $null = $Book.Names.Add($name, ('=''Control Panel''!$N${0}' -f $row))
        $control.Range("O${row}:R${row}").Merge()
        $control.Range("O${row}:R${row}").WrapText = $true
        $control.Range("O$row").Value2 = $help
        $control.Range("J${row}:R${row}").RowHeight = 30
    }
    $value = $control.Range('N30')
    $value.Validation.Delete()
    Add-V32Integer $value 10 1000
    Add-V41Decimal ($control.Range('N31')) 0.5 0.99 'Enter a percentage from 50% to 99%.'
    $guide = $Book.Worksheets.Item('Guide')
    $guide.Range('A32:H32').Merge()
    $guide.Range('A32:H32').WrapText = $true
    $guide.Range('A32:H32').RowHeight = 45
    $guide.Range('A32').Value2 = if ($Private) { '  The forecast bias is uncertain: EV averages over it and EV robust, the lower EV at the ends of its interval, sets the tier. Lines paired with stale team box scores are not priced.' }
                               else { '  EV averages over the uncertain forecast bias; EV robust, the lower EV at the ends of its interval, sets the tier.' }
    $change = $Book.Worksheets.Item('Changelog')
    $change.Range('A20:H20').Merge()
    $change.Range('A20:H20').WrapText = $true
    $change.Range('A20:H20').RowHeight = 33
    $change.Range('A20').Value2 = '  Robust pricing: the forecast bias is estimated with its uncertainty, tiers use EV robust, and stale team box scores are flagged and kept out of evaluation.'
    return $true
}

function Update-V41RobustPricing($Book, $Excel, [string]$ExportsPath) {
    # Rebuilds the market query sheets of a private workbook saved before robust pricing. Market Lines, its typed lines
    # and the Control Panel settings stay; the journal and evaluation are reloaded from the exports.
    $layout = Get-V41Layout $Book $ExportsPath
    if ($layout -eq 'Changed') { throw 'The saved Power Query formulas of the market sheets have changed.' }
    # The retired NBA dates setting occupied Control Panel row 30, where the bias settings now go.
    Remove-V41InputWindowSetting $Book
    if ($layout -eq 'Legacy') {
        foreach ($name in $v41QuerySheets) {
            $old = $Book.Worksheets.Item($name)
            $new = $Book.Worksheets.Add($old)
            $old.Delete()
            $new.Name = $name
        }
        $connections = @(foreach ($connection in $Book.Connections) {
            $text = ''
            try { $text = [string]$connection.OLEDBConnection.Connection } catch { $text = '' }
            foreach ($view in $v41Views) {
                if ($text.Contains('Location=' + $view.Name + ';')) { $connection; break }
            }
        })
        foreach ($connection in $connections) { $connection.Delete() }
        foreach ($view in $v41Views) { $Book.Queries.Item($view.Name).Delete() }
        foreach ($view in $v41Views) { Add-V32Query $Book $view $ExportsPath (Get-V41Query $view $ExportsPath) }
        $journal = $Book.Worksheets.Item('Market Journal')
        $evaluation = $Book.Worksheets.Item('Market Evaluation')
        Set-V41JournalView $journal
        Set-V41EvaluationView $evaluation $true
        $Book.Worksheets.Item('V41 Sources').Visible = 0
        Set-V32Window $Excel $evaluation 6 2
        Set-V32Window $Excel $journal 5 4
        Set-V41ForecastMarketView ($Book.Worksheets.Item('Ensemble Forecast'))
        Set-V41DailyMarketView ($Book.Worksheets.Item('Daily Ensemble Forecasts'))
    }
    $settings = Set-V41RobustSettings $Book $true
    return ($layout -eq 'Legacy') -or $settings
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
