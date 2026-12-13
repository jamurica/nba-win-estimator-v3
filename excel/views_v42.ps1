# v4.2 Q1 points: sheet layouts. Dot-source after queries_v42.ps1 and views_v41.ps1.

$v42MarketDisplay = @(
    @{Header='Line'; Column='line'; Format='0.0'},
    @{Header='Edge'; Column='edge'; Format='+0.0;-0.0;0.0'},
    @{Header='P(over)'; Column='P over'; Format='0.0%'},
    @{Header='P(push)'; Column='P push'; Format='0.0%'},
    @{Header='Side'; Column='side'},
    @{Header='EV'; Column='EV'; Format='+0.0%;-0.0%;0.0%'},
    @{Header='Min odds'; Column='min odds'; Format='0.00'},
    @{Header='Fair line'; Column='fair line'; Format='0.0'},
    @{Header='Tier'; Column='tier'; Tier=$true},
    @{Header='Result'; Column='result'; Result=$true}
)

function Get-V42Column([int]$Number) {
    $name = ''
    while ($Number -gt 0) {
        $remainder = ($Number - 1) % 26
        $name = [char](65 + $remainder) + $name
        $Number = [int][Math]::Floor(($Number - 1) / 26)
    }
    return $name
}

function Get-V42ForecastDisplay {
    $items = @(
        @{Header='NBA date'; Column='NBA date'; Format='yyyy-mm-dd'},
        @{Header='Tipoff (PL)'; Column='Tipoff Poland'; Format='dd.mm.yyyy hh:mm'},
        @{Header='Away'; Column='Away'}, @{Header='Home'; Column='Home'},
        @{Header='Home missing'; Column='Home missing'}, @{Header='Away missing'; Column='Away missing'},
        @{Header='Flags'; Column='Flag status'; Flags=$true},
        @{Header='Home'; Column='B0 home'; Format='0.0'}, @{Header='Away'; Column='B0 away'; Format='0.0'},
        @{Header='Total'; Column='B0 total'; Format='0.0'},
        @{Header='Home'; Column='Offsets home'; Format='0.0'}, @{Header='Away'; Column='Offsets away'; Format='0.0'},
        @{Header='Total'; Column='Offsets total'; Format='0.0'; Bold=$true}
    )
    foreach ($market in $v42Markets.Keys) {
        foreach ($item in $v42MarketDisplay) {
            $entry = @{}
            foreach ($key in $item.Keys) { $entry[$key] = $item[$key] }
            $entry.Column = '{0} {1}' -f $v42Markets[$market],$item.Column
            $items += $entry
        }
    }
    $items += @(
        @{Header='Home'; Column='Actual home Q1'; Format='0'}, @{Header='Away'; Column='Actual away Q1'; Format='0'},
        @{Header='Total'; Column='Actual total Q1'; Format='0'}, @{Header='Q1 result'; Column='Q1 result status'},
        @{Header='Source'; Column='Source'; Source=$true}, @{Header='Priced with'; Column='Priced variant'},
        @{Header='Signal status'; Column='Signal status'}, @{Header='Input revision'; Column='Input revision'; Format='0'},
        @{Header='Q1 model'; Column='Q1 model'}, @{Header='Base model'; Column='Base model'},
        @{Header='League Q1 share'; Column='League Q1 share'; Format='0.0000'},
        @{Header='Issued (PL)'; Column='Issued Poland'; Format='dd.mm.yyyy hh:mm'},
        @{Header='Fixture ID'; Column='Fixture ID'}
    )
    return $items
}

function Set-V42Q1InputsView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Enter missing core players and any Q1 lines for upcoming games. Save and close Excel, then run Import Q1 Inputs.' }
                else { 'Fictional flags and lines for the demo fixtures. The private workbook lists the next seven days of games here.' }
    Set-V32Banner $Sheet 'Q1 Inputs' $subtitle 'N'
    $Sheet.Range('A3:N3').Merge()
    $Sheet.Range('A3:N3').WrapText = $true
    $Sheet.Range('A3:N3').RowHeight = 32
    $Sheet.Range('A3').Value2 = if ($Private) { 'No upcoming fixtures yet. Daily Update lists the next seven days here.' }
                                else { 'Each changed flag or line becomes a new revision when imported. Amber cells are not imported yet.' }
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Q1 Forecasts'!A1", [Type]::Missing, 'Q1 Forecasts')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Q1 Scenarios'!A1", [Type]::Missing, 'Q1 Scenarios')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('G4'), '', "'Q1 Journal'!A1", [Type]::Missing, 'Q1 Journal')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('J4'), '', "'Q1 Evaluation'!A1", [Type]::Missing, 'Q1 Evaluation')
    Set-V32Values ($Sheet.Range('A5')) $v42Q1Headers -Across
    $table = $Sheet.ListObjects.Add(1, $Sheet.Range('A5:T6'), [Type]::Missing, 1)
    $table.Name = 'V42Q1Inputs'
    $table.TableStyle = 'TableStyleMedium2'
    Set-V32Header $table.HeaderRowRange
    $Sheet.Range('A5:T5').RowHeight = 45
    $widths = @(19,12,7,7,10,10,10,10,10,26,17,44,40,40,9,9,9,9,9)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    $Sheet.Range('T:T').EntireColumn.Hidden = $true
    # Text formats come first so that Excel stores identities, flags and timestamps as typed.
    Format-V42Q1Inputs $Sheet $table
    if (!$Private) {
        $games = Get-V42DemoGames | Sort-Object { $_.tipoff },{ $_.fixture_id }
        $first = $true
        foreach ($game in $games) {
            if ($first) { $row = $table.ListRows.Item(1).Range; $first = $false }
            else { $row = $table.ListRows.Add().Range }
            foreach ($column in @(1,2,3,4,5,6,10,12,13,14,15,16,20)) { $row.Cells.Item(1,$column).NumberFormat = '@' }
            Set-V32Values ($row.Cells.Item(1,1)) @($game.fixture_id,$game.game_date,$game.away_team_id,
                $game.home_team_id) -Across
            foreach ($pair in @(@(5,'home_missing'),@(6,'away_missing'))) {
                if ($null -ne $game[$pair[1]]) {
                    $row.Cells.Item(1,$pair[0]).Value2 = $game[$pair[1]]
                    $row.Cells.Item(1,($pair[0] + 10)).Value2 = $game[$pair[1]]
                }
            }
            $index = 7
            foreach ($market in $v42Markets.Keys) {
                if ($game.lines.ContainsKey($market)) {
                    $row.Cells.Item(1,$index).Value2 = [double]$game.lines[$market][0]
                    $row.Cells.Item(1,($index + 10)).Value2 = [double]$game.lines[$market][0]
                }
                $index++
            }
            $row.Cells.Item(1,10).Value2 = $game.notes
            $tipoff = [datetime]::ParseExact((ConvertTo-V41DemoPoland $game.tipoff), "yyyy-MM-dd'T'HH:mm:ss",
                [Globalization.CultureInfo]::InvariantCulture)
            # Windows PowerShell cannot pass a method's numeric result to a COM property without an explicit cast.
            $row.Cells.Item(1,11).Value2 = [double]$tipoff.ToOADate()
            $row.Cells.Item(1,12).Value2 = [string](Get-V42DemoInputStatus $game)
            $row.Cells.Item(1,13).Value2 = [string](Get-V42DemoCoreNames $game 'home')
            $row.Cells.Item(1,14).Value2 = [string](Get-V42DemoCoreNames $game 'away')
            $row.Cells.Item(1,20).Value2 = $game.tipoff
        }
    }
    Format-V42Q1Inputs $Sheet $table
    # Typed flags and lines are compared as text with the stored revision ten columns to the right.
    Add-V32Rule ($Sheet.Range('E6:I2000')) '=AND(E6<>"",""&E6<>""&O6)' $v41Amber
    Add-V32Rule ($Sheet.Range('L6:L2000')) '=LEFT($L6,6)="Issue:"' $v32Red
    Protect-V32Results $Sheet
}

function Set-V42Q1ForecastsView($Book, $Sheet, [bool]$Private) {
    Set-V32Banner $Sheet 'Q1 Forecasts' 'Select an NBA Eastern date. B0 is the league Q1 share times the ensemble points; offsets add your missing-core flags.' 'W'
    $display = Get-V42ForecastDisplay
    $widths = @(12,16,7,7,9,9,12,7,7,7,7,7,7)
    foreach ($market in $v42Markets.Keys) { $widths += @(7,7,8,8,7,8,8,8,7,8) }
    $widths += @(7,7,7,17,12,12,28,9,22,22,9,16,19)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    Set-V41Font ($Sheet.Range('X1:BK60'))
    foreach ($span in @('B4:C4','B5:C5','E5:W5','A6:W6','A7:W7')) { $Sheet.Range($span).Merge() }
    foreach ($cell in @('A4','A5')) { $Sheet.Range($cell).Font.Bold = $true }
    $Sheet.Range('A4').Value2 = 'NBA date'
    $Sheet.Range('A5').Value2 = 'Showing'
    $Sheet.Range('A4:W5').RowHeight = 24
    $Sheet.Range('A6:W7').WrapText = $true
    $Sheet.Range('A6:W7').RowHeight = 30
    $Sheet.Range('A6:A7').Font.Italic = $true
    $Sheet.Range('A6').Value2 = 'Lines come from Q1 Inputs. With both flags entered, prices use B0 + offsets; otherwise B0. EV assumes the default Q1 odds on both sides; a push returns the stake.'
    $Sheet.Range('A7').Value2 = 'Flags count core players expected to miss the game: 0, 1 or 2+. No level correction is applied. Tiers are hypotheses under prospective evaluation, not advice.'
    $Sheet.Range('B4').NumberFormat = '@'
    $Sheet.Range('B4').Value2 = 'Latest slate'
    $Sheet.Range('B4:C4').Interior.Color = $v32Input
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('E4'), '', "'Q1 Inputs'!A1", [Type]::Missing, 'Q1 Inputs')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('G4'), '', "'Q1 Scenarios'!A1", [Type]::Missing, 'Q1 Scenarios')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('I4'), '', "'Q1 Journal'!A1", [Type]::Missing, 'Q1 Journal')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('L4'), '', "'Q1 Evaluation'!A1", [Type]::Missing, 'Q1 Evaluation')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('O4'), '', "'Daily Ensemble Forecasts'!A1", [Type]::Missing, 'Full-game forecasts')

    $Sheet.Range('BF4').Formula2 = '=IFERROR(MATCH("status",V42Q1Forecasts[Row type],0),0)'
    $Sheet.Range('BG4').Formula2 = '=MAX(FILTER(V42Q1Forecasts[NBA date],V42Q1Forecasts[Row type]="game",0))'
    $Sheet.Range('BH4').Formula2 = '=IFERROR(IF($B$4="Latest slate",$BG$4,DATE(VALUE(LEFT($B$4,4)),VALUE(MID($B$4,6,2)),VALUE(RIGHT($B$4,2)))),0)'
    $Sheet.Range('BI4').Formula2 = '=COUNTIFS(V42Q1Forecasts[NBA date],$BH$4,V42Q1Forecasts[Row type],"game")'
    $Sheet.Range('BK5').Formula2 = '=LET(dates,FILTER(V42Q1Forecasts[NBA date],(V42Q1Forecasts[Row type]="game")*ISNUMBER(V42Q1Forecasts[NBA date]),""),VSTACK("Latest slate",IF(COUNT(dates)=0,"",TEXT(SORT(UNIQUE(dates),1,-1),"yyyy-mm-dd"))))'
    $null = $Book.Names.Add('V42Q1Dates', '=''Q1 Forecasts''!$BK$5#')
    Add-V32List ($Sheet.Range('B4')) '=V42Q1Dates' 'Choose the latest slate or a saved NBA Eastern date.'
    # The demo opens on the date with a settled line and a line capped by unconfirmed flags.
    if (!$Private) { $Sheet.Range('B4').Value2 = '2026-01-15' }
    $Sheet.Range('BF:BK').EntireColumn.Hidden = $true
    $saved = if ($Private) { 'Saved Q1 forecasts.' } else { 'Fictional Q1 forecasts.' }
    $Sheet.Range('B5').Formula2 = '=IF($BH$4=0,"",$BH$4)'
    $Sheet.Range('B5').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B5').HorizontalAlignment = -4131
    $Sheet.Range('E5').Formula2 = '=IF($BH$4=0,"No Q1 forecasts yet. Run 16 Fit Q1 Model once, then Daily Update.",$BI$4&IF($BI$4=1," game. "," games. ")&IF(AND($BF$4>0,$BH$4=$BG$4),INDEX(V42Q1Forecasts[Details],$BF$4),"{0}"))' -f $saved
    $Sheet.Range('E5:W5').WrapText = $true
    $Sheet.Range('E5:W5').Interior.Color = $v32Pale

    $bands = @(
        @('A9:G9','Fixture and missing-core flags'), @('H9:J9','B0'), @('K9:M9','B0 + offsets'),
        @('N9:W9','Q1 total line'), @('X9:AG9','Home Q1 line'), @('AH9:AQ9','Away Q1 line'),
        @('AR9:AU9','Actual Q1'), @('AV9:BD9','Source and versions')
    )
    foreach ($band in $bands) { Set-V32Band ($Sheet.Range($band[0])) $band[1] }
    Set-V32Values ($Sheet.Range('A10')) @($display | ForEach-Object { $_.Header }) -Across
    $last = Get-V42Column $display.Count
    Set-V32Header ($Sheet.Range("A10:${last}10"))
    $Sheet.Range("A10:${last}10").RowHeight = 29
    $Sheet.Range("A10:${last}10").HorizontalAlignment = -4108
    $values = ($display | ForEach-Object {
        'IF(V42Q1Forecasts[{0}]="","",V42Q1Forecasts[{0}])' -f $_.Column
    }) -join ','
    $Sheet.Range('A11').Formula2 = '=IFERROR(SORT(FILTER(HSTACK({0}),(V42Q1Forecasts[Row type]="game")*(V42Q1Forecasts[NBA date]=$BH$4)),2,1),"")' -f $values
    $plain = @()
    for ($i = 0; $i -lt $display.Count; $i++) {
        $item = $display[$i]
        $letter = Get-V42Column ($i + 1)
        $span = $Sheet.Range("${letter}11:${letter}60")
        if ($item.ContainsKey('Format')) { $span.NumberFormat = $item.Format }
        if ($item.ContainsKey('Bold') -or $item.ContainsKey('Tier')) { $span.Font.Bold = $true }
        if ($item.ContainsKey('Tier')) { Add-V41TierRules $span "`$${letter}11" }
        elseif ($item.ContainsKey('Result')) { Add-V41ResultRules $span "`$${letter}11" }
        elseif ($item.ContainsKey('Flags')) {
            Add-V32Rule $span ('=OR(${0}11="partial",${0}11="unconfirmed")' -f $letter) $v41Amber
        } elseif ($item.ContainsKey('Source')) { Add-V32Rule $span ('=${0}11="fallback_v3"' -f $letter) $v41Amber }
        else { $plain += "${letter}11:${letter}60" }
    }
    # Stripes skip the columns that carry their own colours, so no two rules compete for a cell.
    # A range address is limited to 255 characters, so the areas are added in groups.
    for ($i = 0; $i -lt $plain.Count; $i += 15) {
        $areas = $plain[$i..([Math]::Min($i + 14, $plain.Count - 1))] -join ','
        Add-V32Rule ($Sheet.Range($areas)) '=AND($A11<>"",MOD(ROW(),2)=0)' $v41Stripe
    }
    $Sheet.Range("C11:${last}60").HorizontalAlignment = -4108
    $Sheet.Range('AX11:AX60,AZ11:BA60,BD11:BD60').HorizontalAlignment = -4131
    $Sheet.Range('H10:J10,N10,X10,AH10').Interior.Color = 0x4C6511
}

function Set-V42Q1ScenariosView($Book, $Sheet, [bool]$Private) {
    Set-V32Banner $Sheet 'Q1 Scenarios' 'Q1 forecasts for each pair of missing-core flags, alternative lines around each entered line and the core players.' 'V'
    $widths = @(13,9,9,9,9,11,9,9,9,18,11,9,9,9,3,12,6,24,9,8,24,16)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    foreach ($span in @('B4:F4','B5:F5','I5:J5','L5:N5','A6:V6')) { $Sheet.Range($span).Merge() }
    foreach ($cell in @('A4','A5','H5','K5')) { $Sheet.Range($cell).Font.Bold = $true }
    $Sheet.Range('A4').Value2 = 'Fixture'
    $Sheet.Range('A5').Value2 = 'Showing'
    $Sheet.Range('H5').Value2 = 'Source'
    $Sheet.Range('K5').Value2 = 'Q1 model'
    $Sheet.Range('A4:V5').RowHeight = 24
    $Sheet.Range('A6').Value2 = 'Rows are the home team''s missing core players, columns the away team''s. 0/0 equals B0; other cells add the fitted offsets with no level correction. Your stored flags are highlighted.'
    $Sheet.Range('A6').WrapText = $true
    $Sheet.Range('A6').Font.Italic = $true
    $Sheet.Range('A6:V6').RowHeight = 30
    $Sheet.Range('B4').NumberFormat = '@'
    $Sheet.Range('B4').Value2 = 'Next fixture'
    $Sheet.Range('B4:F4').Interior.Color = $v32Input
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('H4'), '', "'Q1 Inputs'!A1", [Type]::Missing, 'Q1 Inputs')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('K4'), '', "'Q1 Forecasts'!A1", [Type]::Missing, 'Q1 Forecasts')

    $Sheet.Range('AB5').Formula2 = '=LET(ids,V42Q1Scenarios[Fixture ID],labels,TEXT(V42Q1Scenarios[NBA date],"yyyy-mm-dd")&" "&V42Q1Scenarios[Matchup]&" ["&ids&"]",VSTACK("Next fixture",SORT(UNIQUE(FILTER(labels,ids<>"","")))))'
    $null = $Book.Names.Add('V42Q1Fixtures', '=''Q1 Scenarios''!$AB$5#')
    Add-V32List ($Sheet.Range('B4')) '=V42Q1Fixtures' 'Choose the next fixture or an upcoming fixture with a Q1 forecast.'
    $Sheet.Range('Z3').Formula2 = '=IF($B$4="Next fixture",INDEX($AB$5#,2),$B$4)'
    $Sheet.Range('Z4').Formula2 = '=IFERROR(MID($Z$3,FIND("[",$Z$3)+1,FIND("]",$Z$3)-FIND("[",$Z$3)-1),"")'
    $Sheet.Range('Z5').Formula2 = '=IF($Z$4="","",XLOOKUP(1,(V42Q1Scenarios[Fixture ID]=$Z$4)*(V42Q1Scenarios[Entered]="Yes"),V42Q1Scenarios[Home missing],""))'
    $Sheet.Range('AA5').Formula2 = '=IF($Z$4="","",XLOOKUP(1,(V42Q1Scenarios[Fixture ID]=$Z$4)*(V42Q1Scenarios[Entered]="Yes"),V42Q1Scenarios[Away missing],""))'
    $Sheet.Range('Z:AB').EntireColumn.Hidden = $true
    $Sheet.Range('B5').Formula2 = '=IF($Z$4="","No upcoming fixture with a Q1 forecast. Run Daily Update.",IFERROR(XLOOKUP($Z$4,V42Q1Scenarios[Fixture ID],TEXT(V42Q1Scenarios[NBA date],"yyyy-mm-dd")&"  "&V42Q1Scenarios[Matchup]),"This fixture has no current scenarios. Choose Next fixture."))'
    $Sheet.Range('I5').Formula2 = '=IF($Z$4="","",XLOOKUP($Z$4,V42Q1Scenarios[Fixture ID],V42Q1Scenarios[Source],""))'
    $Sheet.Range('L5').Formula2 = '=IF($Z$4="","",XLOOKUP($Z$4,V42Q1Scenarios[Fixture ID],V42Q1Scenarios[Q1 model],""))'
    $Sheet.Range('B5:F5,I5:J5,L5:N5').Interior.Color = $v32Pale
    $Sheet.Range('B5:F5,I5:J5,L5:N5').HorizontalAlignment = -4131

    $flags = @('0','1','2+')
    $grids = @(@{Start=1; Title='Q1 total'; Column='Total Q1'}, @{Start=6; Title='Home Q1'; Column='Home Q1'},
               @{Start=11; Title='Away Q1'; Column='Away Q1'})
    foreach ($grid in $grids) {
        $label = Get-V42Column $grid.Start
        $end = Get-V42Column ($grid.Start + 3)
        Set-V32Band ($Sheet.Range("${label}8:${end}8")) $grid.Title
        $Sheet.Range("${label}9:${end}12").NumberFormat = '@'
        $Sheet.Range("${label}9").Value2 = 'Home \ Away'
        for ($i = 0; $i -lt 3; $i++) {
            $Sheet.Cells.Item(9, $grid.Start + 1 + $i).Value2 = $flags[$i]
            $Sheet.Cells.Item(10 + $i, $grid.Start).Value2 = $flags[$i]
        }
        Set-V32Header ($Sheet.Range("${label}9:${end}9"))
        $Sheet.Range("${label}10:${label}12").Interior.Color = $v32Teal
        $Sheet.Range("${label}10:${label}12").Font.Color = 0xFFFFFF
        $Sheet.Range("${label}10:${label}12").Font.Bold = $true
        for ($row = 10; $row -le 12; $row++) {
            for ($i = 1; $i -le 3; $i++) {
                $column = Get-V42Column ($grid.Start + $i)
                $cell = $Sheet.Range("$column$row")
                $cell.NumberFormat = '0.0'
                $cell.Formula2 = ('=IF($Z$4="","",XLOOKUP(1,(V42Q1Scenarios[Fixture ID]=$Z$4)*(V42Q1Scenarios[Home missing]=${0}{1})*(V42Q1Scenarios[Away missing]={2}$9),V42Q1Scenarios[{3}],""))' -f $label,$row,$column,$grid.Column)
            }
        }
        $first = Get-V42Column ($grid.Start + 1)
        $values = $Sheet.Range("${first}10:${end}12")
        $values.HorizontalAlignment = -4108
        $values.Font.Size = 13
        $Sheet.Range("${label}9:${end}12").HorizontalAlignment = -4108
        Add-V32Rule $values ('=AND(${0}10=$Z$5,{1}$9=$AA$5)' -f $label,$first) $v32Input
        Add-V32Rule $values ('=AND(${0}10="0",{1}$9="0")' -f $label,$first) $v32Pale
    }
    $Sheet.Range('A9:N12').RowHeight = 24

    Set-V32Band ($Sheet.Range('A14:J14')) 'Alternative lines around the fair line (display only)'
    Set-V32Values ($Sheet.Range('A15')) @('Market','Line','P(over)','P(under)','P(push)','Min odds over','Min odds under',
        'Fair line','Priced with','Note') -Across
    Set-V32Header ($Sheet.Range('A15:J15'))
    $Sheet.Range('A15:J15').HorizontalAlignment = -4108
    $Sheet.Range('A16').Formula2 = '=IF($Z$4="","",IFERROR(FILTER(HSTACK(V42Q1Ladder[Market],V42Q1Ladder[Line],V42Q1Ladder[P over],V42Q1Ladder[P under],V42Q1Ladder[P push],V42Q1Ladder[Min odds over],V42Q1Ladder[Min odds under],V42Q1Ladder[Fair line],V42Q1Ladder[Priced variant],IF(V42Q1Ladder[Line]=V42Q1Ladder[Entered line],"Entered line",IF(V42Q1Ladder[Offset]=0,"Fair line, rounded",""))),V42Q1Ladder[Fixture ID]=$Z$4),"No entered Q1 line for this fixture."))'
    $Sheet.Range('B16:B40,H16:H40').NumberFormat = '0.0'
    $Sheet.Range('C16:E40').NumberFormat = '0.0%'
    $Sheet.Range('F16:G40').NumberFormat = '0.00'
    $Sheet.Range('B16:I40').HorizontalAlignment = -4108
    Add-V32Rule ($Sheet.Range('A16:J40')) '=$J16="Entered line"' $v32Input
    Add-V32Rule ($Sheet.Range('A16:J40')) '=$J16="Fair line, rounded"' $v32Pale

    Set-V32Band ($Sheet.Range('P8:V8')) 'Core players before this NBA date'
    Set-V32Values ($Sheet.Range('P9')) @('Team','Rank','Player','Minutes','Games','Window','Source') -Across
    Set-V32Header ($Sheet.Range('P9:V9'))
    $Sheet.Range('P10').Formula2 = '=IF($Z$4="","",IFERROR(FILTER(HSTACK(V42Q1CorePlayers[Team]&" "&V42Q1CorePlayers[Side],V42Q1CorePlayers[Rank],V42Q1CorePlayers[Player],V42Q1CorePlayers[Window minutes],V42Q1CorePlayers[Window games],IF(V42Q1CorePlayers[Window start]="","",TEXT(V42Q1CorePlayers[Window start],"yyyy-mm-dd")&" to "&TEXT(V42Q1CorePlayers[Window end],"yyyy-mm-dd")),V42Q1CorePlayers[Core source]),V42Q1CorePlayers[Fixture ID]=$Z$4),"No core players listed for this fixture."))'
    $Sheet.Range('S10:S25').NumberFormat = '0.0'
    $Sheet.Range('Q10:Q25,S10:T25').HorizontalAlignment = -4108
    Add-V32Rule ($Sheet.Range('P10:V25')) '=AND($P10<>"",MOD(ROW(),2)=0)' $v41Stripe
    $Sheet.Range('P27').Value2 = 'Box scores through'
    $Sheet.Range('P27').Font.Bold = $true
    $Sheet.Range('R27').Formula2 = '=IFERROR(LET(d,MAX(FILTER(V42Q1CorePlayers[Box scores through],V42Q1CorePlayers[Fixture ID]=$Z$4)),IF(d=0,"",d)),"")'
    $Sheet.Range('R27').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('R27').HorizontalAlignment = -4131
    $Sheet.Range('P28:V29').Merge()
    $Sheet.Range('P28').WrapText = $true
    $Sheet.Range('P28').Font.Italic = $true
    $Sheet.Range('P28').Value2 = 'Core players lead their team in minutes over its recent games before this date. Count those you expect to miss the game.'
    if (!$Private) {
        $game = Get-V42DemoGames | Where-Object { $_.fixture_id -eq 'SYNTH-01' }
        $Sheet.Range('B4').Value2 = '{0} {1} [{2}]' -f $game.game_date,$game.matchup,$game.fixture_id
    }
}

function Set-V42Q1JournalView($Sheet) {
    Set-V32Banner $Sheet 'Q1 Journal' 'Every stored Q1 input revision with its frozen prices and settlement, newest first. Rows are never edited.' 'P'
    $Sheet.Range('A3:P3').Merge()
    $Sheet.Range('A3:P3').WrapText = $true
    $Sheet.Range('A3:P3').RowHeight = 32
    $Sheet.Range('A3').Value2 = 'Times are import times in Poland. Late inputs are kept but never evaluated, and only the latest valid revision per fixture enters Q1 Evaluation.'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Q1 Inputs'!A1", [Type]::Missing, 'Q1 Inputs')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Q1 Evaluation'!A1", [Type]::Missing, 'Q1 Evaluation')
    $count = $v42JournalColumns.Count
    $last = Get-V42Column $count
    $Sheet.Range("A:$last").ColumnWidth = 9
    $Sheet.Range('B:B,F:F').ColumnWidth = 16
    $Sheet.Range('A:A').ColumnWidth = 11
    $Sheet.Range('C:D,H:H').ColumnWidth = 7
    $Sheet.Range('M:M').ColumnWidth = 11
    $Sheet.Range('N:N').ColumnWidth = 22
    Set-V32Header ($Sheet.ListObjects.Item('V42Q1Journal').HeaderRowRange)
    $Sheet.Range("A5:${last}5").RowHeight = 33
    $Sheet.Range('A:A').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B:B,F:F').NumberFormat = 'dd.mm.yyyy hh:mm'
    $Sheet.Range('L:L').NumberFormat = '0.00'
    $Sheet.Range('O:P').NumberFormat = '0.00'
    $formats = @('0.0','0.00','+0.00;-0.00;0.00','0.0%','0.0%','0.0%','','+0.0%;-0.0%;0.0%','0.00','0.0','','','0','',
        '+0.00;-0.00;0.00')
    $index = 0
    foreach ($definition in $v42JournalColumns) {
        $index++
        $name = ($definition -split '\|')[0]
        $letter = Get-V42Column $index
        $column = $Sheet.Range("${letter}:${letter}")
        foreach ($market in $v42Markets.Keys) {
            if (!$name.StartsWith($market + '_')) { continue }
            $field = $name.Substring($market.Length + 1)
            for ($i = 0; $i -lt $v42JournalFields.Count; $i++) {
                if (($v42JournalFields[$i] -split '\|')[0] -ceq $field -and $formats[$i]) { $column.NumberFormat = $formats[$i] }
            }
            if ($field -eq 'tier') { Add-V41TierRules ($Sheet.Range("${letter}6:${letter}100000")) "`$${letter}6" }
            if ($field -eq 'result') { Add-V41ResultRules ($Sheet.Range("${letter}6:${letter}100000")) "`$${letter}6" }
            if ($field -eq 'tier_reason') { $column.ColumnWidth = 30 }
        }
        if ($name -in @('evaluation_note','notes')) { $column.ColumnWidth = 26 }
        if ($name -in @('base_model_version','q1_model_version')) { $column.ColumnWidth = 22 }
        if ($name -eq 'forecast_issued_pl') { $column.NumberFormat = 'dd.mm.yyyy hh:mm'; $column.ColumnWidth = 16 }
        if ($name -eq 'fixture_id') { $column.ColumnWidth = 19 }
        if ($name -eq 'input_id') { $column.EntireColumn.Hidden = $true }
    }
    Add-V32Rule ($Sheet.Range('H6:H100000')) '=$H6="Yes"' $v32Red
}

function Set-V42Q1EvaluationView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Prospective Q1 results: B0, B0 + offsets and your lines on the same games, then typed lines by tier, market and flags. Read every rate with its count.' }
                else { 'Fictional Q1 evaluation. Counts this small say nothing about the model or the tiers.' }
    Set-V32Banner $Sheet 'Q1 Evaluation' $subtitle 'Z'
    $Sheet.Range('A3:Z3').Merge()
    $Sheet.Range('A3:Z3').WrapText = $true
    $Sheet.Range('A3:Z3').RowHeight = 32
    $Sheet.Range('A3').Formula2 = '=IF(SUM(V42Q1PointEvaluation[Games])=0,"No settled Q1 scores yet. Daily Update records Q1 finals from BALLDONTLIE and ESPN.","Errors are actual minus forecast. Line columns cover games with a typed line; the line-game columns score B0 and B0 + offsets on exactly those games. Hit rates show Wilson 95% intervals; a push returns the stake.")'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Q1 Evaluation'!A5", [Type]::Missing, 'Point errors')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Q1 Evaluation'!AB5", [Type]::Missing, 'Typed lines')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F4'), '', "'Q1 Evaluation'!BC5", [Type]::Missing, 'Q1 finals and conflicts')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('J4'), '', "'Q1 Journal'!A1", [Type]::Missing, 'Q1 Journal')
    $bands = @(
        @('A5:E5','Window, flags and target'), @('F5:I5','B0'), @('J5:M5','B0 + offsets'), @('N5:R5','Typed line'),
        @('S5:X5','B0 and B0 + offsets on line games'), @('Y5:Z5','Sample'),
        @('AB5:AK5','Window, market, flags and counts'), @('AL5:AT5','Settled results at recorded odds'),
        @('AU5:AY5','P(over) vs 50% baseline'), @('AZ5:BA5','Sample'), @('BC5:BO5','Q1 finals by source and open conflicts')
    )
    foreach ($band in $bands) { Set-V32Band ($Sheet.Range($band[0])) $band[1] }
    $Sheet.Range('A:BO').ColumnWidth = 9
    $Sheet.Range('A:C,AB:AE').ColumnWidth = 11
    $Sheet.Range('D:E,N:N,AI:AK,AU:AU').ColumnWidth = 12
    $Sheet.Range('Y:Y,AZ:AZ').ColumnWidth = 34
    $Sheet.Range('Z:Z,BA:BA').ColumnWidth = 24
    $Sheet.Range('AA:AA,BB:BB').ColumnWidth = 3
    $Sheet.Range('BD:BD').ColumnWidth = 12
    $Sheet.Range('BE:BE').ColumnWidth = 16
    $Sheet.Range('BM:BM').ColumnWidth = 22
    $Sheet.Range('BN:BO').ColumnWidth = 24
    foreach ($name in @('V42Q1PointEvaluation','V42Q1MarketEvaluation','V42Q1Results')) {
        Set-V32Header ($Sheet.ListObjects.Item($name).HeaderRowRange)
    }
    $Sheet.Range('A6:BO6').RowHeight = 60
    $Sheet.Range('F:H,J:L,O:Q,S:X').NumberFormat = '0.00'
    $Sheet.Range('I:I,M:M,R:R').NumberFormat = '+0.00;-0.00;0.00'
    $Sheet.Range('AO:AQ,AS:AS').NumberFormat = '0.0%'
    $Sheet.Range('AR:AR').NumberFormat = '+0.00;-0.00;0.00'
    $Sheet.Range('AT:AT').NumberFormat = '0.00'
    $Sheet.Range('AV:AY').NumberFormat = '0.000'
    $Sheet.Range('BC:BC').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('BE:BE').NumberFormat = 'dd.mm.yyyy hh:mm'
    Add-V32Rule ($Sheet.Range('D7:D500')) '=AND(ISNUMBER($D7),$D7<30)' $v41Amber
    Add-V32Rule ($Sheet.Range('AG7:AG2000')) '=AND(ISNUMBER($AG7),$AG7<30)' $v41Amber
    Add-V32Rule ($Sheet.Range('AE7:AE2000')) '=$AE7="A"' $v32Input
    Add-V32Rule ($Sheet.Range('AE7:AE2000')) '=$AE7="B"' $v41Amber
    Add-V32Rule ($Sheet.Range('BM7:BM5000')) '=$BM7="Open conflict"' $v32Red
}

function Set-V42Navigation($Book, [bool]$Private) {
    $control = $Book.Worksheets.Item('Control Panel')
    $control.Range('S:S').ColumnWidth = 3
    $control.Range('T:W').ColumnWidth = 9
    $control.Range('X:AB').ColumnWidth = 12
    Set-V41Font ($control.Range('T4:AB30'))
    Set-V32Band ($control.Range('T4:AB4')) 'Q1 points (first quarter)'
    $control.Range('T5:AB5').Merge()
    $control.Range('T6:AB6').Merge()
    $control.Range('T5:AB6').WrapText = $true
    $control.Range('T5').Value2 = '15  Import Q1 Inputs records the flags and lines typed in Q1 Inputs. Daily Update imports them too.'
    $control.Range('T6').Value2 = '16  Fit Q1 Model fits the missing-core offsets and Q1 residuals from local data. Run it after each new ensemble version.'
    $null = $control.Hyperlinks.Add($control.Range('T7'), '', "'Q1 Inputs'!A1", [Type]::Missing, 'Q1 Inputs')
    $null = $control.Hyperlinks.Add($control.Range('V7'), '', "'Q1 Forecasts'!A1", [Type]::Missing, 'Q1 Forecasts')
    $null = $control.Hyperlinks.Add($control.Range('X7'), '', "'Q1 Scenarios'!A1", [Type]::Missing, 'Q1 Scenarios')
    $null = $control.Hyperlinks.Add($control.Range('Z7'), '', "'Q1 Evaluation'!A1", [Type]::Missing, 'Q1 Evaluation')
    $null = $control.Hyperlinks.Add($control.Range('AB7'), '', "'Q1 Evaluation'!BC5", [Type]::Missing, 'Q1 conflicts')
    Set-V32Band ($control.Range('T9:AB9')) 'Q1 settings'
    $settings = @(
        @('Q1 default odds','V42Q1DefaultOdds',1.85,'0.00','Decimal odds assumed for both sides of each new Q1 line.'),
        @('Q1 tier A minimum EV','V42Q1TierAEv',0.05,'0.0%','Expected value per unit stake for tier A.'),
        @('Q1 tier B minimum EV','V42Q1TierBEv',0.02,'0.0%','Expected value per unit stake for tier B, at most tier A.'),
        @('Q1 require confirmed flags','V42Q1RequireConfirmed','On','@','On caps a line at PASS until both flags are entered.'),
        @('Q1 conflict ID','V42Q1ConflictId',$null,'@','Copy an ID from Q1 Evaluation, then run Resolve Result Conflict.'),
        @('Q1 preference','V42Q1ConflictPreference',$null,'@','The Q1 score source to keep. Reason records why.')
    )
    for ($i = 0; $i -lt $settings.Count; $i++) {
        $row = $i + 10
        $label, $name, $default, $format, $help = $settings[$i]
        $control.Range("T${row}:W${row}").Merge()
        $control.Range("T$row").Value2 = $label
        $value = $control.Range("X$row")
        $value.NumberFormat = $format
        if ($default -is [double]) { $value.Value2 = [double]$default }
        elseif ($null -ne $default) { $value.Value2 = [string]$default }
        $value.Interior.Color = $v32Input
        $value.HorizontalAlignment = -4108
        $null = $Book.Names.Add($name, ('=''Control Panel''!$X${0}' -f $row))
        $control.Range("Y${row}:AB${row}").Merge()
        $control.Range("Y${row}:AB${row}").WrapText = $true
        $control.Range("Y$row").Value2 = $help
    }
    $control.Range('X14').HorizontalAlignment = -4131
    $control.Range('T13:AB15').RowHeight = 30
    Add-V41Decimal ($control.Range('X10')) 1.01 10 'Enter decimal odds from 1.01 to 10.'
    Add-V41Decimal ($control.Range('X11')) 0 0.99 'Enter a percentage from 0% to 99%.'
    Add-V41Decimal ($control.Range('X12')) 0 0.99 'Enter a percentage from 0% to 99%, at most the tier A value.'
    Add-V32List ($control.Range('X13')) 'On,Off' 'On prices unconfirmed flags but caps their tier at PASS.'
    Add-V32List ($control.Range('X15')) 'BALLDONTLIE,ESPN' 'Select the Q1 score source to keep.'
    Set-V32Band ($control.Range('T17:AB17')) 'Q1 status'
    $items = @('Q1 Model','Q1 Status','Q1 Forecasts On Slate','Q1 Fallback Forecasts','Q1 Inputs Recorded','Q1 Input Issues',
        'Settled Q1 Lines','Q1 Result Conflicts','Core Lists Through NBA Date')
    for ($i = 0; $i -lt $items.Count; $i++) {
        $row = $i + 18
        $control.Range("T${row}:W${row}").Merge()
        $control.Range("X${row}:AB${row}").Merge()
        $control.Range("T$row").Value2 = $items[$i]
        $control.Range("X$row").Formula2 = '=IF(COUNTIF(V32ControlStatus[Item],T{0})=0,"",INDEX(V32ControlStatus[Value],MATCH(T{0},V32ControlStatus[Item],0)))' -f $row
        $control.Range("X${row}:AB${row}").Interior.Color = $v32Pale
        $control.Range("X${row}:AB${row}").WrapText = $true
        $control.Range("X${row}:AB${row}").HorizontalAlignment = -4131
    }
    Add-V32Rule ($control.Range('X23:AB23')) '=AND(ISNUMBER($X$23),$X$23>0)' $v32Red
    Add-V32Rule ($control.Range('X25:AB25')) '=AND(ISNUMBER($X$25),$X$25>0)' $v32Red
    Add-V32Rule ($control.Range('X19:AB19')) '=AND($X$19<>"",$X$19<>"Ready")' $v41Amber
    $guide = $Book.Worksheets.Item('Guide')
    Set-V32Band ($guide.Range('A33:H33')) 'Q1 points (first quarter)'
    $lines = @(
        '  Run 16 Fit Q1 Model once and again after each new ensemble version. Daily Update then issues B0 and B0 + offsets Q1 forecasts.',
        '  In Q1 Inputs, count the core players each team will miss (0, 1 or 2+) and type any Q1 lines. Save and close Excel, then run Import Q1 Inputs or Daily Update.',
        $(if ($Private) { '  Q1 Forecasts prices each typed line; Q1 Scenarios shows every flag pair and the core players; Q1 Evaluation compares B0, B0 + offsets and your lines.' }
          else { '  Q1 Inputs, Q1 Forecasts, Q1 Scenarios, Q1 Journal and Q1 Evaluation contain fictional data in this workbook.' })
    )
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $row = $i + 34
        $guide.Range("A${row}:H${row}").Merge()
        $guide.Range("A${row}:H${row}").WrapText = $true
        $guide.Range("A${row}:H${row}").RowHeight = 30
        $guide.Range("A$row").Value2 = $lines[$i]
    }
    $change = $Book.Worksheets.Item('Changelog')
    Set-V32Band ($change.Range('A21:H21')) 'v4.2'
    $change.Range('A22:H22').Merge()
    $change.Range('A22:H22').WrapText = $true
    $change.Range('A22:H22').RowHeight = 33
    $change.Range('A22').Value2 = '  Added first-quarter points: B0 and B0 + missing-core offsets, Q1 line pricing, scenarios, core players and prospective Q1 evaluation.'
}
