# Writes every table in an Access database as JSON, using the Jet engine that comes with Windows. The newer Access
# driver can't open Access 97 files, and Jet only runs in the 32-bit PowerShell in C:\Windows\SysWOW64.
param($database, $output)
$connection = New-Object System.Data.OleDb.OleDbConnection("Provider=Microsoft.Jet.OLEDB.4.0;Mode=Read;Data Source=$database")
$connection.Open()
$exact = [Globalization.CultureInfo]::InvariantCulture
$writer = New-Object IO.StreamWriter($output, $false, (New-Object Text.UTF8Encoding($false)))
Add-Type -AssemblyName System.Web.Extensions
$json = New-Object Web.Script.Serialization.JavaScriptSerializer
$json.MaxJsonLength = [int]::MaxValue
foreach ($table in $connection.GetSchema('Tables') | Where-Object { $_.TABLE_TYPE -eq 'TABLE' }) {
    $command = $connection.CreateCommand()
    $command.CommandText = "select * from [$($table.TABLE_NAME)]"
    $reader = $command.ExecuteReader()
    $names = @(0..($reader.FieldCount - 1) | ForEach-Object { $reader.GetName($_) })
    $writer.WriteLine($json.Serialize(@('table', [string]$table.TABLE_NAME, [string[]]$names)))
    while ($reader.Read()) {
        $row = New-Object 'System.Collections.Generic.List[string]'
        for ($i = 0; $i -lt $names.Count; $i++) {
            $v = $reader.GetValue($i)
            if ($v -is [DBNull]) { $row.Add('') }
            elseif ($v -is [string]) { $row.Add('text ' + $v) }
            elseif ($v -is [datetime]) { $row.Add('date ' + $v.ToString('yyyy-MM-ddTHH:mm:ss.fff', $exact)) }
            elseif ($v -is [byte[]]) { $row.Add('bytes ' + [Convert]::ToBase64String($v)) }
            elseif ($v -is [double] -or $v -is [single]) { $row.Add('float ' + ([double]$v).ToString('R', $exact)) }
            elseif ($v -is [decimal]) { $row.Add('decimal ' + $v.ToString($exact)) }
            elseif ($v -is [guid]) { $row.Add('guid ' + $v.ToString()) }
            elseif ($v -is [bool]) { $row.Add('bool ' + [int]$v) }
            else { $row.Add('int ' + $v) }
        }
        $writer.WriteLine($json.Serialize($row.ToArray()))
    }
    $reader.Close()
}
$writer.Close()
$connection.Close()
