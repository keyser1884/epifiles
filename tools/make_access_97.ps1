# Makes an Access 97 database and runs a file of SQL in it, one statement to a line. For the 32-bit PowerShell only.
param($database, $sql, $password = '')
$ErrorActionPreference = 'Stop'
$source = "Provider=Microsoft.Jet.OLEDB.4.0;Data Source=$database;Jet OLEDB:Engine Type=4;Jet OLEDB:Database Password=$password"
$catalog = New-Object -ComObject ADOX.Catalog
[void]$catalog.Create($source)
[void]$catalog.ActiveConnection.Close()
$connection = New-Object System.Data.OleDb.OleDbConnection($source)
$connection.Open()
foreach ($line in [IO.File]::ReadAllLines($sql, [Text.Encoding]::UTF8)) {
    $command = $connection.CreateCommand()
    $command.CommandText = $line
    [void]$command.ExecuteNonQuery()
}
$connection.Close()
