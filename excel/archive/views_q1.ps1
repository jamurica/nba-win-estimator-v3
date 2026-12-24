# Q1 Points Estimator v1.0: sheet layouts. Dot-source after queries_q1.ps1 and views_v41.ps1, whose formatting
# helpers (tier and result rules, fonts, decimal validation) this workbook reuses.

$q1pMarketDisplay = @(
    @{Header='Line'; Column='line'; Format='0.0'; Highlight=$true},
    @{Header='Edge'; Column='edge'; Format='+0.0;-0.0;0.0'},
    @{Header='Edge vs fair'; Column='edge vs fair'; Format='+0.0;-0.0;0.0'},
    @{Header='P(over)'; Column='P over'; Format='0.0%'},
    @{Header='P(push)'; Column='P push'; Format='0.0%'},
    @{Header='Side'; Column='side'},
    @{Header='EV'; Column='EV'; Format='+0.0%;-0.0%;0.0%'},
    @{Header='EV robust'; Column='EV robust'; Format='+0.0%;-0.0%;0.0%'},
    @{Header='Min odds'; Column='min odds'; Format='0.00'},
    @{Header='Fair line'; Column='fair line'; Format='0.0'},
    @{Header='Bias used'; Column='bias used'; Format='+0.00;-0.00;0.00'},
    @{Header='Bias SD'; Column='bias SD'; Format='0.00'},
    @{Header='Tier'; Column='tier'; Tier=$true},
    @{Header='Result'; Column='result'; Result=$true}
)
$q1pMarketGroups = @{total='Q1 total line'; home='Home Q1 line'; away='Away Q1 line'}

function Get-Q1PColumn([int]$Number) {
    $name = ''
    while ($Number -gt 0) {
        $remainder = ($Number - 1) % 26
        $name = [char](65 + $remainder) + $name
        $Number = [int][Math]::Floor(($Number - 1) / 26)
    }
    return $name
}

function Get-Q1PForecastDisplay {
    # Each item names its Q1PForecasts column; Group gives the band above the headers.
    $fixture = 'Fixture and missing-core flags'
    $items = @(
        @{Group=$fixture; Header='NBA date'; Column='NBA date'; Format='yyyy-mm-dd'},
        @{Group=$fixture; Header='Tipoff (PL)'; Column='Tipoff Poland'; Format='dd.mm.yyyy hh:mm'},
        @{Group=$fixture; Header='Away'; Column='Away'}, @{Group=$fixture; Header='Home'; Column='Home'},
        @{Group=$fixture; Header='Home missing'; Column='Home missing'},
        @{Group=$fixture; Header='Away missing'; Column='Away missing'},
        @{Group=$fixture; Header='Flags'; Column='Flag status'; Flags=$true},
        @{Group='B0'; Header='Home'; Column='B0 home'; Format='0.0'; Highlight=$true},
        @{Group='B0'; Header='Away'; Column='B0 away'; Format='0.0'; Highlight=$true},
        @{Group='B0'; Header='Total'; Column='B0 total'; Format='0.0'; Highlight=$true},
        @{Group='B0 + offsets'; Header='Home'; Column='Offsets home'; Format='0.0'},
        @{Group='B0 + offsets'; Header='Away'; Column='Offsets away'; Format='0.0'},
        @{Group='B0 + offsets'; Header='Total'; Column='Offsets total'; Format='0.0'; Bold=$true}
    )
    foreach ($market in $q1pMarkets.Keys) {
        foreach ($item in $q1pMarketDisplay) {
            $entry = @{Group=$q1pMarketGroups[$market]}
            foreach ($key in $item.Keys) { $entry[$key] = $item[$key] }
            $entry.Column = '{0} {1}' -f $q1pMarkets[$market],$item.Column
            $items += $entry
        }
    }
    $actual = 'Actual Q1'
    $shadow = 'Challenger (shadow)'
    $source = 'Source and versions'
    $items += @(
        @{Group=$actual; Header='Home'; Column='Actual home Q1'; Format='0'},
        @{Group=$actual; Header='Away'; Column='Actual away Q1'; Format='0'},
        @{Group=$actual; Header='Total'; Column='Actual total Q1'; Format='0'},
        @{Group=$actual; Header='Q1 result'; Column='Q1 result status'},
        @{Group=$shadow; Header='Home'; Column='Challenger home'; Format='0.0'},
        @{Group=$shadow; Header='Away'; Column='Challenger away'; Format='0.0'},
        @{Group=$shadow; Header='Total'; Column='Challenger total'; Format='0.0'; Bold=$true},
        @{Group=$shadow; Header='Total edge'; Column='Challenger total edge'; Format='+0.0;-0.0;0.0'},
        @{Group=$shadow; Header='Home edge'; Column='Challenger home edge'; Format='+0.0;-0.0;0.0'},
        @{Group=$shadow; Header='Away edge'; Column='Challenger away edge'; Format='+0.0;-0.0;0.0'},
        @{Group=$shadow; Header='Flags'; Column='Challenger flag status'; Flags=$true},
        @{Group=$source; Header='Active Q1 model'; Column='Active Q1 model'; Left=$true},
        @{Group=$source; Header='Source'; Column='Source'; Source=$true},
        @{Group=$source; Header='Priced with'; Column='Priced variant'},
        @{Group=$source; Header='Signal status'; Column='Signal status'; Left=$true; Status=$true},
        @{Group=$source; Header='Pricing method'; Column='Pricing method'; Left=$true},
        @{Group=$source; Header='Bias note'; Column='Bias note'; Left=$true},
        @{Group=$source; Header='Input revision'; Column='Input revision'; Format='0'},
        @{Group=$source; Header='Q1 model'; Column='Q1 model'; Left=$true},
        @{Group=$source; Header='Challenger model'; Column='Challenger model'; Left=$true},
        @{Group=$source; Header='Base model'; Column='Base model'; Left=$true},
        @{Group=$source; Header='League Q1 share'; Column='League Q1 share'; Format='0.0000'},
        @{Group=$source; Header='Issued (PL)'; Column='Issued Poland'; Format='dd.mm.yyyy hh:mm'},
        @{Group=$source; Header='Challenger issued (PL)'; Column='Challenger issued Poland'; Format='dd.mm.yyyy hh:mm'},
        @{Group=$source; Header='Fixture ID'; Column='Fixture ID'; Left=$true}
    )
    return $items
}

function Add-Q1PLink($Sheet, [string]$Cell, [string]$Target, [string]$Text) {
    $null = $Sheet.Hyperlinks.Add($Sheet.Range($Cell), '', $Target, [Type]::Missing, $Text)
}

function Add-Q1PStripes($Sheet, [string[]]$Areas, [string]$Rule) {
    # A range address is limited to 255 characters, so the areas are added in groups.
    for ($i = 0; $i -lt $Areas.Count; $i += 12) {
        $group = $Areas[$i..([Math]::Min($i + 11, $Areas.Count - 1))] -join ','
        Add-V32Rule ($Sheet.Range($group)) $Rule $v41Stripe
    }
}

function Set-Q1PInputsView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Enter missing core players and any Q1 lines for upcoming games. Save and close Excel, then run Import Q1 Inputs.' }
                else { 'Fictional flags and lines for the demo fixtures. The private workbook lists the games of the current NBA date here.' }
    Set-V32Banner $Sheet 'Q1 Inputs' $subtitle 'N'
    $Sheet.Range('A3:N3').Merge()
    $Sheet.Range('A3:N3').WrapText = $true
    $Sheet.Range('A3:N3').RowHeight = 32
    $Sheet.Range('A3').Value2 = if ($Private) { 'No upcoming fixtures yet. Daily Update lists the games of the current NBA date here.' }
                                else { 'Each changed flag or line becomes a new revision when imported. Amber cells are not imported yet.' }
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Q1 Forecasts'!A1", [Type]::Missing, 'Q1 Forecasts')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Q1 Scenarios'!A1", [Type]::Missing, 'Q1 Scenarios')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('G4'), '', "'Q1 Journal'!A1", [Type]::Missing, 'Q1 Journal')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('J4'), '', "'Q1 Evaluation'!A1", [Type]::Missing, 'Q1 Evaluation')
    Set-V32Values ($Sheet.Range('A5')) $q1pInputHeaders -Across
    $table = $Sheet.ListObjects.Add(1, $Sheet.Range('A5:T6'), [Type]::Missing, 1)
    $table.Name = 'Q1PInputs'
    $table.TableStyle = 'TableStyleMedium2'
    Set-V32Header $table.HeaderRowRange
    $Sheet.Range('A5:T5').RowHeight = 45
    $widths = @(19,12,7,7,10,10,10,10,10,26,17,44,40,40,9,9,9,9,9)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    $Sheet.Range('T:T').EntireColumn.Hidden = $true
    # Text formats come first so that Excel stores identities, flags and timestamps as typed.
    Format-Q1PInputs $Sheet $table
    if (!$Private) {
        $games = Get-Q1PDemoGames | Sort-Object { $_.tipoff },{ $_.fixture_id }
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
            foreach ($market in $q1pMarkets.Keys) {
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
            $row.Cells.Item(1,12).Value2 = [string](Get-Q1PDemoInputStatus $game)
            $row.Cells.Item(1,13).Value2 = [string](Get-Q1PDemoCoreNames $game 'home')
            $row.Cells.Item(1,14).Value2 = [string](Get-Q1PDemoCoreNames $game 'away')
            $row.Cells.Item(1,20).Value2 = $game.tipoff
        }
    }
    Format-Q1PInputs $Sheet $table
    # Typed flags and lines are compared as text with the stored revision ten columns to the right.
    Add-V32Rule ($Sheet.Range('E6:I2000')) '=AND(E6<>"",""&E6<>""&O6)' $v41Amber
    Add-V32Rule ($Sheet.Range('L6:L2000')) '=LEFT($L6,6)="Issue:"' $v32Red
    Protect-V32Results $Sheet
}

function Set-Q1PForecastsView($Book, $Sheet, [bool]$Private) {
    Set-V32Banner $Sheet 'Q1 Forecasts' 'Select an NBA Eastern date. B0 is the league Q1 share times the full-game ensemble points; offsets add your missing-core flags; the Challenger is a standalone shadow model.' 'W'
    $display = Get-Q1PForecastDisplay
    $last = Get-Q1PColumn $display.Count
    # Hidden helper cells sit in CK:CN, to the right of every display column. A workbook saved before robust pricing
    # kept them in CA:CD; the rebuild of Update-Q1PRobustPricing starts from new sheets.
    if ($display.Count -ge 88) { throw 'Q1 Forecasts has more display columns than its helper cells allow.' }
    for ($i = 0; $i -lt $display.Count; $i++) {
        $item = $display[$i]
        $width = if ($item.ContainsKey('Left')) { 22 } elseif ($item.Header -like '*(PL)') { 16 } else { 8 }
        if ($i -eq 0) { $width = 12 } elseif ($item.Header -in @('Flags','Q1 result','Signal status')) { $width = 12 }
        $Sheet.Columns.Item($i+1).ColumnWidth = $width
    }
    $Sheet.Range('E:F').ColumnWidth = 9
    Set-V41Font ($Sheet.Range("X1:${last}60"))
    foreach ($span in @('B4:C4','B5:C5','E5:W5','A6:W6','A7:W7')) { $Sheet.Range($span).Merge() }
    foreach ($cell in @('A4','A5')) { $Sheet.Range($cell).Font.Bold = $true }
    $Sheet.Range('A4').Value2 = 'NBA date'
    $Sheet.Range('A5').Value2 = 'Showing'
    $Sheet.Range('A4:W5').RowHeight = 24
    $Sheet.Range('A6:W7').WrapText = $true
    $Sheet.Range('A6:W7').RowHeight = 30
    $Sheet.Range('A6:A7').Font.Italic = $true
    $Sheet.Range('A6').Value2 = 'Lines come from Q1 Inputs. Prices and tiers use the active Q1 model: B0 + offsets when both flags are entered, otherwise B0. EV assumes the default Q1 odds on both sides; a push returns the stake.'
    $Sheet.Range('A7').Value2 = 'Flags count core players expected to miss the game: 0, 1 or 2+. Challenger columns are shadow forecasts for comparison; like B0 + offsets, it counts a blank flag as 0. Tiers are hypotheses, not advice.'
    $Sheet.Range('B4').NumberFormat = '@'
    $Sheet.Range('B4').Value2 = 'Latest slate'
    $Sheet.Range('B4:C4').Interior.Color = $v32Input
    Add-Q1PLink $Sheet 'E4' "'Q1 Inputs'!A1" 'Q1 Inputs'
    Add-Q1PLink $Sheet 'G4' "'Q1 Scenarios'!A1" 'Q1 Scenarios'
    Add-Q1PLink $Sheet 'I4' "'Q1 Journal'!A1" 'Q1 Journal'
    Add-Q1PLink $Sheet 'L4' "'Q1 Evaluation'!A1" 'Q1 Evaluation'
    Add-Q1PLink $Sheet 'O4' "'Q1 Model Comparison'!A1" 'Q1 Model Comparison'

    $Sheet.Range('CK4').Formula2 = '=IFERROR(MATCH("status",Q1PForecasts[Row type],0),0)'
    $Sheet.Range('CL4').Formula2 = '=MAX(FILTER(Q1PForecasts[NBA date],Q1PForecasts[Row type]="game",0))'
    $Sheet.Range('CM4').Formula2 = '=IFERROR(IF($B$4="Latest slate",$CL$4,DATE(VALUE(LEFT($B$4,4)),VALUE(MID($B$4,6,2)),VALUE(RIGHT($B$4,2)))),0)'
    $Sheet.Range('CN4').Formula2 = '=COUNTIFS(Q1PForecasts[NBA date],$CM$4,Q1PForecasts[Row type],"game")'
    Add-V32List ($Sheet.Range('B4')) '=Q1PDates' 'Choose the latest slate or a saved NBA Eastern date.'
    # The demo opens on the date with a settled line and a line capped by unconfirmed flags.
    if (!$Private) { $Sheet.Range('B4').Value2 = '2026-01-15' }
    $Sheet.Range('CK:CN').EntireColumn.Hidden = $true
    $saved = if ($Private) { 'Saved Q1 forecasts.' } else { 'Fictional Q1 forecasts.' }
    $Sheet.Range('B5').Formula2 = '=IF($CM$4=0,"",$CM$4)'
    $Sheet.Range('B5').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B5').HorizontalAlignment = -4131
    $Sheet.Range('E5').Formula2 = '=IF($CM$4=0,"No Q1 forecasts yet. Run 16 Fit Q1 Model and 17 Train Q1 Challenger once, then Daily Update.",$CN$4&IF($CN$4=1," game. "," games. ")&IF(AND($CK$4>0,$CM$4=$CL$4),INDEX(Q1PForecasts[Details],$CK$4),"{0}"))' -f $saved
    $Sheet.Range('E5:W5').WrapText = $true
    $Sheet.Range('E5:W5').Interior.Color = $v32Pale

    # Bands follow the groups of consecutive display columns.
    $start = 0
    for ($i = 1; $i -le $display.Count; $i++) {
        if ($i -lt $display.Count -and $display[$i].Group -ceq $display[$start].Group) { continue }
        Set-V32Band ($Sheet.Range(('{0}9:{1}9' -f (Get-Q1PColumn ($start + 1)),(Get-Q1PColumn $i)))) $display[$start].Group
        $start = $i
    }
    Set-V32Values ($Sheet.Range('A10')) @($display | ForEach-Object { $_.Header }) -Across
    Set-V32Header ($Sheet.Range("A10:${last}10"))
    $Sheet.Range("A10:${last}10").RowHeight = 29
    $Sheet.Range("A10:${last}10").HorizontalAlignment = -4108
    $values = ($display | ForEach-Object {
        'IF(Q1PForecasts[{0}]="","",Q1PForecasts[{0}])' -f $_.Column
    }) -join ','
    $Sheet.Range('A11').Formula2 = '=IFERROR(SORT(FILTER(HSTACK({0}),(Q1PForecasts[Row type]="game")*(Q1PForecasts[NBA date]=$CM$4)),2,1),"")' -f $values
    $Sheet.Range("C11:${last}60").HorizontalAlignment = -4108
    $plain = @()
    for ($i = 0; $i -lt $display.Count; $i++) {
        $item = $display[$i]
        $letter = Get-Q1PColumn ($i + 1)
        $span = $Sheet.Range("${letter}11:${letter}60")
        if ($item.ContainsKey('Format')) { $span.NumberFormat = $item.Format }
        if ($item.ContainsKey('Bold') -or $item.ContainsKey('Tier')) { $span.Font.Bold = $true }
        if ($item.ContainsKey('Left')) { $span.HorizontalAlignment = -4131 }
        if ($item.ContainsKey('Highlight')) { $Sheet.Range("${letter}10").Interior.Color = 0x4C6511 }
        if ($item.Group -ceq 'Challenger (shadow)') { $span.Font.Color = 0x6E5A4A }
        if ($item.ContainsKey('Tier')) { Add-V41TierRules $span "`$${letter}11" }
        elseif ($item.ContainsKey('Result')) { Add-V41ResultRules $span "`$${letter}11" }
        elseif ($item.ContainsKey('Flags')) {
            Add-V32Rule $span ('=OR(${0}11="partial",${0}11="unconfirmed")' -f $letter) $v41Amber
        } elseif ($item.ContainsKey('Source')) { Add-V32Rule $span ('=${0}11="fallback_v3"' -f $letter) $v41Amber }
        elseif ($item.ContainsKey('Status')) { Add-V32Rule $span ('=${0}11="{1}"' -f $letter,$v41Stale) $v41Amber }
        else { $plain += "${letter}11:${letter}60" }
    }
    # Stripes skip the columns that carry their own colours, so no two rules compete for a cell.
    Add-Q1PStripes $Sheet $plain '=AND($A11<>"",MOD(ROW(),2)=0)'
}

function Set-Q1PScenariosView($Book, $Sheet, [bool]$Private) {
    Set-V32Banner $Sheet 'Q1 Scenarios' 'Q1 forecasts of the chosen model for each pair of missing-core flags, alternative lines around each entered line and the core players.' 'V'
    $widths = @(13,9,9,9,9,11,9,9,9,18,11,9,9,9,3,12,6,24,9,8,24,16)
    for ($i = 0; $i -lt $widths.Count; $i++) { $Sheet.Columns.Item($i+1).ColumnWidth = $widths[$i] }
    foreach ($span in @('B4:F4','I4:J4','B5:F5','I5:J5','L5:N5','A6:V6')) { $Sheet.Range($span).Merge() }
    foreach ($cell in @('A4','H4','A5','H5','K5')) { $Sheet.Range($cell).Font.Bold = $true }
    $Sheet.Range('A4').Value2 = 'Fixture'
    $Sheet.Range('H4').Value2 = 'Model'
    $Sheet.Range('A5').Value2 = 'Showing'
    $Sheet.Range('H5').Value2 = 'Source'
    $Sheet.Range('K5').Value2 = 'Q1 model'
    $Sheet.Range('A4:V5').RowHeight = 24
    $Sheet.Range('A6').Value2 = 'Rows are the home team''s missing core players, columns the away team''s. For B0+offsets, 0/0 equals B0 and other cells add the fitted offsets with no level correction; the Challenger adds its own bucket effects. Your stored flags are highlighted.'
    $Sheet.Range('A6').WrapText = $true
    $Sheet.Range('A6').Font.Italic = $true
    $Sheet.Range('A6:V6').RowHeight = 30
    $Sheet.Range('B4').NumberFormat = '@'
    $Sheet.Range('B4').Value2 = 'Next fixture'
    $Sheet.Range('I4').NumberFormat = '@'
    $Sheet.Range('I4').Value2 = 'B0+offsets'
    $Sheet.Range('B4:F4,I4:J4').Interior.Color = $v32Input
    Add-Q1PLink $Sheet 'L4' "'Q1 Inputs'!A1" 'Q1 Inputs'
    Add-Q1PLink $Sheet 'N4' "'Q1 Forecasts'!A1" 'Q1 Forecasts'
    Add-V32List ($Sheet.Range('B4')) '=Q1PFixtures' 'Choose the next fixture or an upcoming fixture with a Q1 forecast.'
    Add-V32List ($Sheet.Range('I4')) 'B0+offsets,Challenger' 'B0+offsets is the active family today; the Challenger runs in shadow.'

    # Hidden helpers: the chosen fixture ID, the model and the stored flags of that model's grid.
    $Sheet.Range('Z3').Formula2 = '=IF($B$4="Next fixture",IFERROR(INDEX(Q1PFixtures,2),""),$B$4)'
    $Sheet.Range('Z4').Formula2 = '=IFERROR(MID($Z$3,FIND("[",$Z$3)+1,FIND("]",$Z$3)-FIND("[",$Z$3)-1),"")'
    $Sheet.Range('AA4').Formula2 = '=IF($I$4="","B0+offsets",$I$4)'
    $match = '(Q1PScenarios[Fixture ID]=$Z$4)*(Q1PScenarios[Model]=$AA$4)'
    $Sheet.Range('Z5').Formula2 = ('=IF($Z$4="","",XLOOKUP(1,{0}*(Q1PScenarios[Entered]="Yes"),Q1PScenarios[Home missing],""))' -f $match)
    $Sheet.Range('AA5').Formula2 = ('=IF($Z$4="","",XLOOKUP(1,{0}*(Q1PScenarios[Entered]="Yes"),Q1PScenarios[Away missing],""))' -f $match)
    $Sheet.Range('Z:AB').EntireColumn.Hidden = $true
    $Sheet.Range('B5').Formula2 = '=IF($Z$4="","No upcoming fixture with a Q1 forecast. Run Daily Update.",IFERROR(XLOOKUP($Z$4,Q1PScenarios[Fixture ID],TEXT(Q1PScenarios[NBA date],"yyyy-mm-dd")&"  "&Q1PScenarios[Matchup]),"This fixture has no current scenarios. Choose Next fixture."))'
    $Sheet.Range('I5').Formula2 = ('=IF($Z$4="","",XLOOKUP(1,{0},Q1PScenarios[Source],"No forecast from this model"))' -f $match)
    $Sheet.Range('L5').Formula2 = ('=IF($Z$4="","",XLOOKUP(1,{0},Q1PScenarios[Q1 model],""))' -f $match)
    $Sheet.Range('B5:F5,I5:J5,L5:N5').Interior.Color = $v32Pale
    $Sheet.Range('B5:F5,I5:J5,L5:N5').HorizontalAlignment = -4131

    $flags = @('0','1','2+')
    $grids = @(@{Start=1; Title='Q1 total'; Column='Total Q1'}, @{Start=6; Title='Home Q1'; Column='Home Q1'},
               @{Start=11; Title='Away Q1'; Column='Away Q1'})
    foreach ($grid in $grids) {
        $label = Get-Q1PColumn $grid.Start
        $end = Get-Q1PColumn ($grid.Start + 3)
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
                $column = Get-Q1PColumn ($grid.Start + $i)
                $cell = $Sheet.Range("$column$row")
                $cell.NumberFormat = '0.0'
                $cell.Formula2 = ('=IF($Z$4="","",XLOOKUP(1,{0}*(Q1PScenarios[Home missing]=${1}{2})*(Q1PScenarios[Away missing]={3}$9),Q1PScenarios[{4}],""))' -f $match,$label,$row,$column,$grid.Column)
            }
        }
        $first = Get-Q1PColumn ($grid.Start + 1)
        $values = $Sheet.Range("${first}10:${end}12")
        $values.HorizontalAlignment = -4108
        $values.Font.Size = 13
        $Sheet.Range("${label}9:${end}12").HorizontalAlignment = -4108
        Add-V32Rule $values ('=AND(${0}10=$Z$5,{1}$9=$AA$5)' -f $label,$first) $v32Input
        Add-V32Rule $values ('=AND($AA$4="B0+offsets",${0}10="0",{1}$9="0")' -f $label,$first) $v32Pale
    }
    $Sheet.Range('A9:N12').RowHeight = 24

    Set-V32Band ($Sheet.Range('A14:J14')) 'Alternative lines around the fair line of the priced model (display only)'
    Set-V32Values ($Sheet.Range('A15')) @('Market','Line','P(over)','P(under)','P(push)','Min odds over','Min odds under',
        'Fair line','Priced with','Note') -Across
    Set-V32Header ($Sheet.Range('A15:J15'))
    $Sheet.Range('A15:J15').HorizontalAlignment = -4108
    $Sheet.Range('A16').Formula2 = '=IF($Z$4="","",IFERROR(FILTER(HSTACK(Q1PLadder[Market],Q1PLadder[Line],Q1PLadder[P over],Q1PLadder[P under],Q1PLadder[P push],Q1PLadder[Min odds over],Q1PLadder[Min odds under],Q1PLadder[Fair line],Q1PLadder[Priced variant],IF(Q1PLadder[Line]=Q1PLadder[Entered line],"Entered line",IF(Q1PLadder[Offset]=0,"Fair line, rounded",""))),Q1PLadder[Fixture ID]=$Z$4),"No entered Q1 line for this fixture."))'
    $Sheet.Range('B16:B40,H16:H40').NumberFormat = '0.0'
    $Sheet.Range('C16:E40').NumberFormat = '0.0%'
    $Sheet.Range('F16:G40').NumberFormat = '0.00'
    $Sheet.Range('B16:I40').HorizontalAlignment = -4108
    Add-V32Rule ($Sheet.Range('A16:J40')) '=$J16="Entered line"' $v32Input
    Add-V32Rule ($Sheet.Range('A16:J40')) '=$J16="Fair line, rounded"' $v32Pale

    Set-V32Band ($Sheet.Range('P8:V8')) 'Core players before this NBA date'
    Set-V32Values ($Sheet.Range('P9')) @('Team','Rank','Player','Minutes','Games','Window','Source') -Across
    Set-V32Header ($Sheet.Range('P9:V9'))
    $Sheet.Range('P10').Formula2 = '=IF($Z$4="","",IFERROR(FILTER(HSTACK(Q1PCorePlayers[Team]&" "&Q1PCorePlayers[Side],Q1PCorePlayers[Rank],Q1PCorePlayers[Player],Q1PCorePlayers[Window minutes],Q1PCorePlayers[Window games],IF(Q1PCorePlayers[Window start]="","",TEXT(Q1PCorePlayers[Window start],"yyyy-mm-dd")&" to "&TEXT(Q1PCorePlayers[Window end],"yyyy-mm-dd")),Q1PCorePlayers[Core source]),Q1PCorePlayers[Fixture ID]=$Z$4),"No core players listed for this fixture."))'
    $Sheet.Range('S10:S25').NumberFormat = '0.0'
    $Sheet.Range('Q10:Q25,S10:T25').HorizontalAlignment = -4108
    Add-V32Rule ($Sheet.Range('P10:V25')) '=AND($P10<>"",MOD(ROW(),2)=0)' $v41Stripe
    $Sheet.Range('P27').Value2 = 'Box scores through'
    $Sheet.Range('P27').Font.Bold = $true
    $Sheet.Range('R27').Formula2 = '=IFERROR(LET(d,MAX(FILTER(Q1PCorePlayers[Box scores through],Q1PCorePlayers[Fixture ID]=$Z$4)),IF(d=0,"",d)),"")'
    $Sheet.Range('R27').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('R27').HorizontalAlignment = -4131
    $Sheet.Range('P28:V29').Merge()
    $Sheet.Range('P28').WrapText = $true
    $Sheet.Range('P28').Font.Italic = $true
    $Sheet.Range('P28').Value2 = 'Core players lead their team in minutes over its recent games before this date. Count those you expect to miss the game.'
    if (!$Private) {
        $game = Get-Q1PDemoGames | Where-Object { $_.fixture_id -eq 'SYNTH-01' }
        $Sheet.Range('B4').Value2 = '{0} {1} [{2}]' -f $game.game_date,$game.matchup,$game.fixture_id
    }
}

function Set-Q1PJournalView($Sheet) {
    Set-V32Banner $Sheet 'Q1 Journal' 'Every stored Q1 input revision with its frozen prices and settlement, newest first. Rows are never edited.' 'P'
    $Sheet.Range('A3:P3').Merge()
    $Sheet.Range('A3:P3').WrapText = $true
    $Sheet.Range('A3:P3').RowHeight = 32
    $Sheet.Range('A3').Value2 = 'Times are import times in Poland. Late inputs are kept but never evaluated, and only the latest valid revision per fixture enters Q1 Evaluation.'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Q1 Inputs'!A1", [Type]::Missing, 'Q1 Inputs')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Q1 Evaluation'!A1", [Type]::Missing, 'Q1 Evaluation')
    $count = $q1pJournalColumns.Count
    $last = Get-Q1PColumn $count
    $Sheet.Range("A:$last").ColumnWidth = 9
    $Sheet.Range('B:B,F:F').ColumnWidth = 16
    $Sheet.Range('A:A').ColumnWidth = 11
    $Sheet.Range('C:D,H:H').ColumnWidth = 7
    $Sheet.Range('M:M').ColumnWidth = 11
    $Sheet.Range('N:N').ColumnWidth = 22
    $Sheet.Range('O:O').ColumnWidth = 16
    Set-V32Header ($Sheet.ListObjects.Item('Q1PJournal').HeaderRowRange)
    $Sheet.Range("A5:${last}5").RowHeight = 33
    $Sheet.Range('A:A').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('B:B,F:F').NumberFormat = 'dd.mm.yyyy hh:mm'
    $Sheet.Range('L:L').NumberFormat = '0.00'
    $Sheet.Range('P:Q').NumberFormat = '0.00'
    Add-V32Rule ($Sheet.Range('N6:N100000')) ('=$N6="{0}"' -f $v41Stale) $v41Amber
    # The fourth part of each per-market field definition is its display format.
    $formats = @{}
    foreach ($field in $q1pJournalFields) {
        $parts = $field -split '\|'
        if ($parts.Count -ge 4) { $formats[$parts[0]] = $parts[3] }
    }
    $index = 0
    foreach ($definition in $q1pJournalColumns) {
        $index++
        $name = ($definition -split '\|')[0]
        $letter = Get-Q1PColumn $index
        $column = $Sheet.Range("${letter}:${letter}")
        foreach ($market in $q1pMarkets.Keys) {
            if (!$name.StartsWith($market + '_')) { continue }
            $field = $name.Substring($market.Length + 1)
            if ($formats.ContainsKey($field)) { $column.NumberFormat = $formats[$field] }
            if ($field -in @('tier','shadow_tier')) { Add-V41TierRules ($Sheet.Range("${letter}6:${letter}100000")) "`$${letter}6" }
            if ($field -eq 'result') { Add-V41ResultRules ($Sheet.Range("${letter}6:${letter}100000")) "`$${letter}6" }
            if ($field -eq 'tier_reason') { $column.ColumnWidth = 30 }
        }
        if ($name -in @('pricing_method','shadow_method')) { $column.ColumnWidth = 16 }
        if ($name -eq 'bias_note') { $column.ColumnWidth = 40 }
        if ($name -in @('evaluation_note','notes')) { $column.ColumnWidth = 26 }
        if ($name -in @('base_model_version','q1_model_version')) { $column.ColumnWidth = 22 }
        if ($name -eq 'forecast_issued_pl') { $column.NumberFormat = 'dd.mm.yyyy hh:mm'; $column.ColumnWidth = 16 }
        if ($name -eq 'fixture_id') { $column.ColumnWidth = 19 }
        if ($name -eq 'input_id') { $column.EntireColumn.Hidden = $true }
    }
    Add-V32Rule ($Sheet.Range('H6:H100000')) '=$H6="Yes"' $v32Red
}

function Set-Q1PEvaluationView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Prospective Q1 results: B0, B0 + offsets and your lines on the same games, then typed lines by tier, market and flags. The Challenger is in Q1 Model Comparison.' }
                else { 'Fictional Q1 evaluation. Counts this small say nothing about the model or the tiers.' }
    Set-V32Banner $Sheet 'Q1 Evaluation' $subtitle 'Z'
    $Sheet.Range('A3:Z3').Merge()
    $Sheet.Range('A3:Z3').WrapText = $true
    $Sheet.Range('A3:Z3').RowHeight = 45
    $Sheet.Range('A3').Formula2 = '=IF(SUM(Q1PPointEvaluation[Games])=0,"No settled Q1 scores yet. Daily Update records Q1 finals from BALLDONTLIE and ESPN.","Errors are actual minus forecast. Line columns cover games with a typed line; the line-game columns score B0 and B0 + offsets on exactly those games. Hit rates show Wilson 95% intervals; a push returns the stake. Stale rows used stale team box scores and stay out of the Fresh rows. As recorded grades each line with the method it was priced with.")'
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('A4'), '', "'Q1 Evaluation'!A5", [Type]::Missing, 'Point errors')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('C4'), '', "'Q1 Evaluation'!AD5", [Type]::Missing, 'Typed lines')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('F4'), '', "'Q1 Evaluation'!BH5", [Type]::Missing, 'Q1 finals and conflicts')
    $null = $Sheet.Hyperlinks.Add($Sheet.Range('J4'), '', "'Q1 Journal'!A1", [Type]::Missing, 'Q1 Journal')
    # Letters follow the column lists: points A:AB, typed lines AD:BF and finals BH:BT.
    $bands = @(
        @('A5:G5','Data, window, flags and target'), @('H5:K5','B0'), @('L5:O5','B0 + offsets'), @('P5:T5','Typed line'),
        @('U5:Z5','B0 and B0 + offsets on line games'), @('AA5:AB5','Sample'),
        @('AD5:AP5','Data, method, window, market, flags and counts'), @('AQ5:AY5','Settled results at recorded odds'),
        @('AZ5:BD5','P(over) vs 50% baseline'), @('BE5:BF5','Sample'), @('BH5:BT5','Q1 finals by source and open conflicts')
    )
    foreach ($band in $bands) { Set-V32Band ($Sheet.Range($band[0])) $band[1] }
    $Sheet.Range('A:BT').ColumnWidth = 9
    $Sheet.Range('B:D,AF:AI').ColumnWidth = 11
    $Sheet.Range('AE:AE').ColumnWidth = 16
    $Sheet.Range('E:G,P:P,AM:AP,AZ:AZ').ColumnWidth = 12
    $Sheet.Range('AA:AA,BE:BE').ColumnWidth = 34
    $Sheet.Range('AB:AB,BF:BF').ColumnWidth = 24
    $Sheet.Range('AC:AC,BG:BG').ColumnWidth = 3
    $Sheet.Range('BI:BI').ColumnWidth = 12
    $Sheet.Range('BJ:BJ').ColumnWidth = 16
    $Sheet.Range('BR:BR').ColumnWidth = 22
    $Sheet.Range('BS:BT').ColumnWidth = 24
    foreach ($name in @('Q1PPointEvaluation','Q1PMarketEvaluation','Q1PResults')) {
        Set-V32Header ($Sheet.ListObjects.Item($name).HeaderRowRange)
    }
    $Sheet.Range('A6:BT6').RowHeight = 60
    $Sheet.Range('H:J,L:N,Q:S,U:Z').NumberFormat = '0.00'
    $Sheet.Range('K:K,O:O,T:T').NumberFormat = '+0.00;-0.00;0.00'
    $Sheet.Range('AT:AV,AX:AX').NumberFormat = '0.0%'
    $Sheet.Range('AW:AW').NumberFormat = '+0.00;-0.00;0.00'
    $Sheet.Range('AY:AY').NumberFormat = '0.00'
    $Sheet.Range('BA:BD').NumberFormat = '0.000'
    $Sheet.Range('BH:BH').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('BJ:BJ').NumberFormat = 'dd.mm.yyyy hh:mm'
    Add-V32Rule ($Sheet.Range('E7:E500')) '=AND(ISNUMBER($E7),$E7<30)' $v41Amber
    Add-V32Rule ($Sheet.Range('A7:A500')) '=$A7="Stale"' $v41Amber
    Add-V32Rule ($Sheet.Range('AK7:AK2000')) '=AND(ISNUMBER($AK7),$AK7<30)' $v41Amber
    Add-V32Rule ($Sheet.Range('AI7:AI2000')) '=$AI7="A"' $v32Input
    Add-V32Rule ($Sheet.Range('AI7:AI2000')) '=$AI7="B"' $v41Amber
    Add-V32Rule ($Sheet.Range('AD7:AD2000')) '=$AD7="Stale"' $v41Amber
    Add-V32Rule ($Sheet.Range('BR7:BR5000')) '=$BR7="Open conflict"' $v32Red
}

function Set-Q1PHelpers($Book, $Sheet) {
    # Lists behind the drop-downs; the sheet stays hidden.
    Set-V32Values ($Sheet.Range('A1')) @('Forecast dates','','Scenario fixtures','','Model choices') -Across
    $Sheet.Range('A2').Formula2 = '=LET(dates,FILTER(Q1PForecasts[NBA date],(Q1PForecasts[Row type]="game")*ISNUMBER(Q1PForecasts[NBA date]),""),VSTACK("Latest slate",IF(COUNT(dates)=0,"",TEXT(SORT(UNIQUE(dates),1,-1),"yyyy-mm-dd"))))'
    $Sheet.Range('C2').Formula2 = '=LET(ids,Q1PScenarios[Fixture ID],labels,TEXT(Q1PScenarios[NBA date],"yyyy-mm-dd")&" "&Q1PScenarios[Matchup]&" ["&ids&"]",VSTACK("Next fixture",SORT(UNIQUE(FILTER(labels,ids<>"","")))))'
    $Sheet.Range('E2').Formula2 = '=UNIQUE(VSTACK(FILTER(Q1PRegistry[Model ID],(Q1PRegistry[Kind]="Ridge Challenger")*(Q1PRegistry[Status]<>"Unavailable"),"ROLLBACK"),"ROLLBACK"))'
    $null = $Book.Names.Add('Q1PDates', '=''Q1 Helpers''!$A$2#')
    $null = $Book.Names.Add('Q1PFixtures', '=''Q1 Helpers''!$C$2#')
    $null = $Book.Names.Add('Q1PModelChoices', '=''Q1 Helpers''!$E$2#')
    $Sheet.Range('A:E').ColumnWidth = 28
}

function Set-Q1PComparisonView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'B0, B0 + offsets and the Challenger on the same prospective games, and the non-inferiority gate for promoting a Challenger. Read every number with its count.' }
                else { 'Fictional model comparison and gate. Counts this small say nothing about the models.' }
    Set-V32Banner $Sheet 'Q1 Model Comparison' $subtitle 'V'
    $Sheet.Range('A3:V3').Merge()
    $Sheet.Range('A3:V3').WrapText = $true
    $Sheet.Range('A3:V3').RowHeight = 45
    $Sheet.Range('A3').Formula2 = '=IF(SUM(Q1PComparison[Games])=0,"No common Q1 games yet. A game counts when B0, B0 + offsets and the Challenger were all issued before tipoff and its Q1 score is accepted. Run 18 Evaluate Q1 Models after Daily Update.","Difference is Challenger MAE minus active model MAE on shared settled games after the Challenger''s training cutoff. A Challenger passes with at least N games, 8 two-week blocks and a 95% upper bound below +M for both targets. Games with a stale forecast are left out and counted. Errors on the right are actual minus forecast.")'
    Add-Q1PLink $Sheet 'A4' "'Q1 Model Comparison'!A5" 'Non-inferiority gate'
    Add-Q1PLink $Sheet 'D4' "'Q1 Model Comparison'!X5" 'Model errors'
    Add-Q1PLink $Sheet 'G4' "'Q1 Control Panel'!A22" 'Gate settings'
    Add-Q1PLink $Sheet 'J4' "'Model Registry'!A1" 'Model Registry'
    # Letters follow the column lists: the gate A:V and the errors X:BG.
    Set-V32Band ($Sheet.Range('A5:V5')) 'Non-inferiority gate: Challenger minus active model, 14-day block bootstrap'
    Set-V32Band ($Sheet.Range('X5:BG5')) 'Errors on common prospective games'
    foreach ($name in @('Q1PPromotion','Q1PComparison')) { Set-V32Header ($Sheet.ListObjects.Item($name).HeaderRowRange) }
    $Sheet.Range('A6:BG6').RowHeight = 45
    $Sheet.Range('A:BG').ColumnWidth = 9
    $Sheet.Range('A:A,C:C').ColumnWidth = 24
    $Sheet.Range('B:B,R:S,Y:AA').ColumnWidth = 12
    $Sheet.Range('U:U').ColumnWidth = 48
    $Sheet.Range('V:V,BG:BG').ColumnWidth = 22
    $Sheet.Range('W:W').ColumnWidth = 3
    $Sheet.Range('BE:BF').ColumnWidth = 20
    $Sheet.Range('B:B').NumberFormat = 'yyyy-mm-dd'
    $Sheet.Range('J:J').NumberFormat = '0.00'
    $Sheet.Range('K:L').NumberFormat = '0.000'
    $Sheet.Range('M:O').NumberFormat = '+0.000;-0.000;0.000'
    $Sheet.Range('U:U').WrapText = $true
    $Sheet.Range('AE:AG,AI:AK,AM:AO,AR:AT,AV:BD').NumberFormat = '0.00'
    $Sheet.Range('AH:AH,AL:AL,AP:AP,AU:AU').NumberFormat = '+0.00;-0.00;0.00'
    foreach ($column in @('R','S')) {
        $span = $Sheet.Range("${column}7:${column}200")
        Add-V32Rule $span ('=${0}7="Pass"' -f $column) $v32Input
        Add-V32Rule $span ('=${0}7="Fail"' -f $column) $v32Red
        Add-V32Rule $span ('=LEFT(${0}7,12)="Insufficient"' -f $column) $v41Amber
    }
    Add-V32Rule ($Sheet.Range('T7:T200')) '=$T7=1' $v32Input
    Add-V32Rule ($Sheet.Range('AB7:AB2000')) '=AND(ISNUMBER($AB7),$AB7<30)' $v41Amber
    Add-V32Rule ($Sheet.Range('X7:X2000')) '=$X7="Stale"' $v41Amber
}

function Add-Q1PSetting($Book, $Sheet, [int]$Row, [string]$Label, [string]$Name, $Default, [string]$Format, [string]$Help) {
    $Sheet.Range("A${Row}:D${Row}").Merge()
    $Sheet.Range("A$Row").Value2 = $Label
    $value = $Sheet.Range("E$Row")
    $value.NumberFormat = $Format
    if ($Default -is [double] -or $Default -is [int]) { $value.Value2 = [double]$Default }
    elseif ($null -ne $Default) { $value.Value2 = [string]$Default }
    $value.Interior.Color = $v32Input
    $value.HorizontalAlignment = -4108
    $null = $Book.Names.Add($Name, ('=''Q1 Control Panel''!$E${0}' -f $Row))
    $Sheet.Range("F${Row}:L${Row}").Merge()
    $Sheet.Range("F${Row}:L${Row}").WrapText = $true
    $Sheet.Range("F$Row").Value2 = $Help
    $Sheet.Range("A${Row}:L${Row}").RowHeight = 30
}

function Set-Q1PControlPanelView($Book, $Sheet, [bool]$Private) {
    $suffix = if ($Private) { '' } else { ' Demo: the values below are fictional.' }
    Set-V32Banner $Sheet 'Q1 Control Panel' ('Settings that the launcher reads from this workbook, the Q1 operations and the latest Q1 status.' + $suffix) 'L'
    $Sheet.Range('A:D').ColumnWidth = 9
    $Sheet.Range('E:E').ColumnWidth = 30
    $Sheet.Range('F:L').ColumnWidth = 12
    Set-V32Band ($Sheet.Range('A4:L4')) 'Q1 operations in update_forecasts.cmd'
    $operations = @(
        '1   Daily Update issues B0, B0 + offsets and Challenger Q1 forecasts, imports Q1 Inputs, records Q1 finals and refreshes this workbook.',
        '15  Import Q1 Inputs records the flags and lines typed in Q1 Inputs. Daily Update imports them too.',
        '16  Fit Q1 Model refits B0 and the missing-core offsets from local data.',
        '17  Train Q1 Challenger fits the standalone Ridge Challenger and registers it in shadow; it never becomes active on its own.',
        '18  Evaluate Q1 Models scores every model on common prospective games and checks the non-inferiority gate below.',
        '19  Change Active Q1 Model activates the selected Challenger only if its gate passes, or restores the previous model with ROLLBACK. Type CONFIRM when asked.',
        '10  Resolve Result Conflict uses the Q1 conflict cells below when a Q1 conflict ID is filled.',
        'Run 16 and 17 again after each new ensemble version or a Champion change.'
    )
    for ($i = 0; $i -lt $operations.Count; $i++) {
        $row = $i + 5
        $Sheet.Range("A${row}:L${row}").Merge()
        $Sheet.Range("A${row}:L${row}").WrapText = $true
        $Sheet.Range("A${row}:L${row}").RowHeight = 30
        $Sheet.Range("A$row").Value2 = $operations[$i]
    }
    $Sheet.Range('A12').Font.Bold = $true
    Add-Q1PLink $Sheet 'A13' "'Q1 Inputs'!A1" 'Q1 Inputs'
    Add-Q1PLink $Sheet 'C13' "'Q1 Forecasts'!A1" 'Q1 Forecasts'
    Add-Q1PLink $Sheet 'E13' "'Q1 Model Comparison'!A1" 'Q1 Model Comparison'
    Add-Q1PLink $Sheet 'G13' "'Model Registry'!A1" 'Model Registry'
    Add-Q1PLink $Sheet 'J13' "'Q1 Evaluation'!A1" 'Q1 Evaluation'

    Set-V32Band ($Sheet.Range('A15:L15')) 'Pricing settings'
    Add-Q1PSetting $Book $Sheet 16 'Q1 default odds' 'Q1PDefaultOdds' 1.85 '0.00' 'Decimal odds assumed for both sides of each new Q1 line.'
    Add-Q1PSetting $Book $Sheet 17 'Q1 tier A minimum EV' 'Q1PTierAEv' 0.05 '0.0%' 'Expected value per unit stake for tier A.'
    Add-Q1PSetting $Book $Sheet 18 'Q1 tier B minimum EV' 'Q1PTierBEv' 0.02 '0.0%' 'Expected value per unit stake for tier B, at most tier A.'
    Add-Q1PSetting $Book $Sheet 19 'Q1 require confirmed flags' 'Q1PRequireConfirmed' 'On' '@' 'On caps a line at PASS until both flags are entered.'
    Add-V41Decimal ($Sheet.Range('E16')) 1.01 10 'Enter decimal odds from 1.01 to 10.'
    Add-V41Decimal ($Sheet.Range('E17')) 0 0.99 'Enter a percentage from 0% to 99%.'
    Add-V41Decimal ($Sheet.Range('E18')) 0 0.99 'Enter a percentage from 0% to 99%, at most the tier A value.'
    Add-V32List ($Sheet.Range('E19')) 'On,Off' 'On prices unconfirmed flags but caps their tier at PASS.'
    Add-Q1PSetting $Book $Sheet 20 'Q1 bias minimum games' 'Q1PBiasMinGames' 30 '0' 'Settled games of the last 30 NBA dates needed before the current bias enters the estimate. A whole number from 10 to 1000.'
    Add-Q1PSetting $Book $Sheet 21 'Q1 bias credible level' 'Q1PBiasCredibleLevel' 0.9 '0%' 'Width of the bias interval; the lower EV at its ends (EV robust) sets the tier. From 50% to 99%.'
    $Sheet.Range('E20').Validation.Delete()
    Add-V32Integer ($Sheet.Range('E20')) 10 1000
    Add-V41Decimal ($Sheet.Range('E21')) 0.5 0.99 'Enter a percentage from 50% to 99%.'

    Set-V32Band ($Sheet.Range('A22:L22')) 'Promotion gate for 18 Evaluate Q1 Models and 19 Change Active Q1 Model'
    Add-Q1PSetting $Book $Sheet 23 'Q1 promotion minimum games (N)' 'Q1PPromotionMinGames' 300 '0' 'Shared settled games after the Challenger''s training cutoff, flags pooled. A whole number from 100 to 5000.'
    Add-Q1PSetting $Book $Sheet 24 'Q1 non-inferiority margin (M)' 'Q1PNonInferiorityMargin' 0.05 '0.00' 'Points. The upper 95% bound of the Challenger-minus-active MAE difference must stay below +M. From 0.01 to 0.50.'
    $Sheet.Range('E23').Validation.Delete()
    Add-V32Integer ($Sheet.Range('E23')) 100 5000
    Add-V41Decimal ($Sheet.Range('E24')) 0.01 0.5 'Enter a margin from 0.01 to 0.50 points.'
    $Sheet.Range('A25:L25').Merge()
    $Sheet.Range('A25:L25').WrapText = $true
    $Sheet.Range('A25:L25').RowHeight = 45
    $Sheet.Range('A25').Font.Italic = $true
    $Sheet.Range('A25').Value2 = 'The Challenger exists for independence from the full-game ensemble, not because it is better. It may replace the active model only when it is not worse by more than M: at least N games and 8 two-week calendar blocks, and a 95% block-bootstrap upper bound below +M for both mean team Q1 MAE and Q1 total MAE. Invalid values stop only operations 18 and 19.'

    Set-V32Band ($Sheet.Range('A27:L27')) 'Model change (19) and Q1 result conflicts (10)'
    Add-Q1PSetting $Book $Sheet 28 'Q1 selected model' 'Q1PSelectedModel' $null '@' 'A registered Challenger to activate, or ROLLBACK to restore the previous Q1 model.'
    Add-Q1PSetting $Book $Sheet 29 'Q1 operation reason' 'Q1POperationReason' $null '@' 'Why you change the model or resolve a conflict. Required for 19.'
    Add-Q1PSetting $Book $Sheet 30 'Q1 conflict ID' 'Q1PConflictId' $null '@' 'Copy an ID from Q1 Evaluation, then run 10 Resolve Result Conflict.'
    Add-Q1PSetting $Book $Sheet 31 'Q1 conflict preference' 'Q1PConflictPreference' $null '@' 'The Q1 score source to keep.'
    Add-V32List ($Sheet.Range('E28')) '=Q1PModelChoices' 'Choose a registered Challenger or ROLLBACK.'
    Add-V32List ($Sheet.Range('E31')) 'BALLDONTLIE,ESPN' 'Select the Q1 score source to keep.'
    $Sheet.Range('E28:E31').HorizontalAlignment = -4131

    Set-V32Band ($Sheet.Range('A33:L33')) 'Q1 status after the last operation'
    for ($i = 0; $i -lt $q1pStatusItems.Count; $i++) {
        $row = $i + 34
        $Sheet.Range("A${row}:D${row}").Merge()
        $Sheet.Range("E${row}:L${row}").Merge()
        $Sheet.Range("A$row").Value2 = $q1pStatusItems[$i]
        $Sheet.Range("E$row").Formula2 = '=IF(COUNTIF(Q1PControlStatus[Item],A{0})=0,"",INDEX(Q1PControlStatus[Value],MATCH(A{0},Q1PControlStatus[Item],0)))' -f $row
        $Sheet.Range("E${row}:L${row}").Interior.Color = $v32Pale
        $Sheet.Range("E${row}:L${row}").WrapText = $true
        $Sheet.Range("E${row}:L${row}").HorizontalAlignment = -4131
    }
    # Rows follow $q1pStatusItems from row 34.
    $Sheet.Range('A36:L36').RowHeight = 45
    $Sheet.Range('A50:L50').RowHeight = 32
    Add-V32Rule ($Sheet.Range('E35:L35')) '=AND($E$35<>"",$E$35<>"Success")' $v41Amber
    Add-V32Rule ($Sheet.Range('E40:L40')) '=AND($E$40<>"",$E$40<>"Ready")' $v41Amber
    Add-V32Rule ($Sheet.Range('E45:L45')) '=IFERROR(VALUE($E$45),0)>0' $v32Red
    Add-V32Rule ($Sheet.Range('E46:L46')) '=IFERROR(VALUE($E$46),0)>0' $v41Amber
    Add-V32Rule ($Sheet.Range('E48:L48')) '=IFERROR(VALUE($E$48),0)>0' $v32Red
    Add-V32Rule ($Sheet.Range('E50:L50')) '=LEFT($E$50,5)="Stale"' $v41Amber
    Add-V32Rule ($Sheet.Range('E52:L52')) '=$E$52="Pass"' $v32Input
}

function Set-Q1PRegistryView($Sheet, [bool]$Private) {
    $subtitle = if ($Private) { 'Q1 models: B0 and the Ridge Challengers. Change the active Q1 model only with 19 Change Active Q1 Model after its gate passes.' }
                else { 'Fictional Q1 models. The private workbook lists every registered B0 model and Challenger.' }
    Set-V32Banner $Sheet 'Model Registry' $subtitle 'O'
    $Sheet.Range('A3:O3').Merge()
    $Sheet.Range('A3:O3').WrapText = $true
    $Sheet.Range('A3:O3').RowHeight = 32
    $Sheet.Range('A3').Value2 = 'The active Q1 model prices Q1 lines. A Ridge Challenger runs in shadow; ROLLBACK restores the previous Q1 model. Full-game models stay in the full-game workbook.'
    Set-V32Header ($Sheet.ListObjects.Item('Q1PRegistry').HeaderRowRange)
    $Sheet.Range('A5:O5').RowHeight = 33
    $Sheet.Range('A:O').ColumnWidth = 11
    $Sheet.Range('A:A,C:C,K:K').ColumnWidth = 30
    $Sheet.Range('E:E,J:J').ColumnWidth = 22
    $Sheet.Range('N:O').ColumnWidth = 24
    $Sheet.Range('F:H').NumberFormat = 'yyyy-mm-dd'
    Add-V32Rule ($Sheet.Range('C6:C500')) '=$C6="Q1 Champion"' $v32Input
    Add-V32Rule ($Sheet.Range('C6:C500')) '=$C6="Q1 challenger (shadow)"' $v41Amber
    Add-V32Rule ($Sheet.Range('C6:C500')) '=$C6="Unavailable"' $v32Red
}

function Set-Q1PText($Sheet, [int]$Row, [string]$Text) {
    $line = $Sheet.Range("A${Row}:H${Row}")
    $line.Merge()
    $line.WrapText = $true
    $line.RowHeight = 32
    $Sheet.Range("A$Row").Value2 = '  ' + $Text
}

function Set-Q1PGuide($Sheet, [bool]$Private) {
    Set-V32Banner $Sheet 'Q1 Points Estimator v1.0' 'First-quarter points for NBA games: forecasts, your missing-core flags and Q1 lines, and a prospective evaluation of every model.' 'H'
    $Sheet.Range('A:H').ColumnWidth = 15.8
    $sections = @(
        @('Daily routine', @(
            'Close this workbook, then run 1 Daily Update from update_forecasts.cmd. It issues Q1 forecasts for the next games and refreshes this workbook.',
            'In Q1 Inputs, count the core players each team will miss (0, 1 or 2+) and type any Q1 lines. Save and close Excel, then run 15 Import Q1 Inputs or Daily Update.',
            'Q1 Forecasts prices each typed line with the active Q1 model. Q1 Scenarios shows every flag pair for each model, alternative lines and the core players.',
            'The forecast bias is uncertain: EV averages over it, and EV robust, the lower EV at the ends of its interval, sets the tier. Lines paired with stale team box scores are not priced.',
            'Q1 Journal keeps every stored input revision. Q1 Evaluation scores the priced models and your lines; Q1 Model Comparison adds the Challenger and the gate.')),
        @('Models', @(
            'B0 is the league Q1 share times the full-game ensemble points. B0 + offsets adds fitted effects for your missing-core flags. Both come from 16 Fit Q1 Model.',
            'The Challenger is a standalone Ridge model on pregame team strength, Q1 scoring history and the same flags. 17 Train Q1 Challenger registers it in shadow.',
            'Run 16 and 17 again after each new ensemble version or a Champion change. 18 Evaluate Q1 Models updates the comparison and the non-inferiority gate.',
            '19 Change Active Q1 Model needs a passing gate, a reason and your typed CONFIRM. ROLLBACK restores the previous Q1 model.')),
        @('Workbooks', @(
            'The launcher reads Q1 settings, flags and lines only from this workbook. The full-game workbook keeps its own settings and inputs.',
            $(if ($Private) { 'Daily Update refreshes every recognised workbook in outputs; the Q1 operations refresh only this one.' }
              else { 'Every sheet in this Demo workbook contains fictional data. Build a private workbook with build_excel_q1.ps1 -DataDirectory.' })))
    )
    $row = 4
    foreach ($section in $sections) {
        Set-V32Band ($Sheet.Range("A${row}:H${row}")) $section[0]
        $row++
        foreach ($text in $section[1]) { Set-Q1PText $Sheet $row $text; $row++ }
        $row++
    }
    $links = @(@('Q1 Forecasts','A'),@('Q1 Inputs','C'),@('Q1 Model Comparison','E'),@('Q1 Control Panel','G'))
    foreach ($link in $links) { Add-Q1PLink $Sheet ('{0}{1}' -f $link[1],$row) ("'{0}'!A1" -f $link[0]) $link[0] }
}

function Set-Q1PChangelog($Sheet) {
    Set-V32Banner $Sheet 'Changelog' 'Changes to the Q1 Points Estimator workbook.' 'H'
    $Sheet.Range('A:H').ColumnWidth = 15.8
    Set-V32Band ($Sheet.Range('A4:H4')) 'v1.0'
    Set-Q1PText $Sheet 5 'First release as its own workbook: B0 and B0 + offsets forecasts, the shadow Ridge Challenger, Q1 line pricing, scenarios and core players.'
    Set-Q1PText $Sheet 6 'Added the model comparison on common prospective games and the non-inferiority gate for changing the active Q1 model.'
    Set-Q1PText $Sheet 7 'The Q1 sheets left the full-game workbook, which returned to the v4.1 layout. Q1 settings and inputs now live only here.'
    Set-Q1PText $Sheet 8 'Robust pricing: the forecast bias is estimated with its uncertainty, tiers use EV robust, and stale team box scores are flagged and kept out of evaluation.'
}

function New-Q1PWorkbook($Book, $Excel, [string]$ExportsPath, [bool]$Private) {
    # Lays out every sheet of a workbook whose only sheet is an empty Guide, in display order.
    $sheets = @{Guide=$Book.Worksheets.Item(1)}
    $previous = $sheets.Guide
    foreach ($name in $q1pSheets[1..($q1pSheets.Count - 1)]) {
        $sheet = $Book.Worksheets.Add([Type]::Missing, $previous)
        $sheet.Name = $name
        $sheets[$name] = $sheet
        $previous = $sheet
    }
    try {
        $null = $Book.Names.Add('Q1PNameCheck', '=1')
        $Book.Names.Item('Q1PNameCheck').Delete()
    } catch { throw 'Excel did not accept the Q1P name prefix of the workbook names.' }
    foreach ($view in $q1pViews) { Add-V32Query $Book $view $ExportsPath (Get-Q1PQuery $view $ExportsPath) }
    Set-Q1PHelpers $Book $sheets['Q1 Helpers']
    Set-Q1PInputsView $sheets['Q1 Inputs'] $Private
    Set-Q1PForecastsView $Book $sheets['Q1 Forecasts'] $Private
    Set-Q1PScenariosView $Book $sheets['Q1 Scenarios'] $Private
    Set-Q1PJournalView $sheets['Q1 Journal']
    Set-Q1PEvaluationView $sheets['Q1 Evaluation'] $Private
    Set-Q1PComparisonView $sheets['Q1 Model Comparison'] $Private
    Set-Q1PControlPanelView $Book $sheets['Q1 Control Panel'] $Private
    Set-Q1PRegistryView $sheets['Model Registry'] $Private
    Set-Q1PGuide $sheets['Guide'] $Private
    Set-Q1PChangelog $sheets['Changelog']
    $sheets['Q1 Sources'].Visible = 0
    $sheets['Q1 Helpers'].Visible = 0
    Set-V32Window $Excel $sheets['Changelog'] 0
    Set-V32Window $Excel $sheets['Model Registry'] 5 1
    Set-V32Window $Excel $sheets['Q1 Control Panel'] 0
    Set-V32Window $Excel $sheets['Q1 Model Comparison'] 6 0
    Set-V32Window $Excel $sheets['Q1 Evaluation'] 6 0
    Set-V32Window $Excel $sheets['Q1 Journal'] 5 4
    Set-V32Window $Excel $sheets['Q1 Inputs'] 5 4
    Set-V32Window $Excel $sheets['Q1 Scenarios'] 0 0
    Set-V32Window $Excel $sheets['Q1 Forecasts'] 10 4
    Set-V32Window $Excel $sheets['Guide'] 0
    if ($Private) { $null = $sheets['Q1 Forecasts'].Activate() }
}

function Update-Q1PRobustPricing($Book, $Excel, [string]$ExportsPath) {
    # A private workbook saved before robust pricing is laid out again in the same file: its settings and every typed
    # flag, line and note carry over, and the exports reload the rest. Returns whether the workbook was rebuilt.
    $layout = Get-Q1PLayout $Book $ExportsPath
    if ($layout -eq 'Changed') { throw 'The saved Power Query formulas of the Q1 workbook have changed.' }
    if ($layout -eq 'Current') { return $false }
    $carry = Read-Q1PSavedInputs $Book
    $old = @($Book.Worksheets | ForEach-Object { $_ })
    $guide = $Book.Worksheets.Add($old[0])
    foreach ($sheet in $old) { $sheet.Delete() }
    foreach ($connection in @($Book.Connections | ForEach-Object { $_ })) { $connection.Delete() }
    foreach ($query in @($Book.Queries | ForEach-Object { $_ })) { $query.Delete() }
    foreach ($name in @($Book.Names | Where-Object { $_.Name -like 'Q1P*' })) { $name.Delete() }
    $guide.Name = 'Guide'
    if ($Book.Worksheets.Count -ne 1 -or $Book.Queries.Count -or $Book.Connections.Count) {
        throw 'The Q1 workbook could not be cleared for its new layout.'
    }
    New-Q1PWorkbook $Book $Excel $ExportsPath $true
    $null = Write-Q1PCarriedInputs $Book $carry
    return $true
}
