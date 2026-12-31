# Encrypts a file as Epi Info 7 does, with the same .NET classes and the same steps as EncryptStringToFile, EncryptFile,
# Zip and CompressDataPackage in CDC's source.
# Use: make_data_packages.ps1 -Source answers.xml -Out package.edp7 -Password secret [-Old]
param([string]$Source, [string]$Out, [string]$Password, [switch]$Old)
$ErrorActionPreference = 'Stop'

function Compress-Bytes([byte[]]$Bytes) {
    $m = New-Object IO.MemoryStream
    $z = New-Object IO.Compression.GZipStream($m, [IO.Compression.CompressionMode]::Compress, $true)
    $z.Write($Bytes, 0, $Bytes.Length); $z.Close()
    , $m.ToArray()
}

if ($Old) {
    $plain = Compress-Bytes ([IO.File]::ReadAllBytes($Source))
    $length = $plain.Length - 1   # EncryptFile leaves off the last byte
} else {
    $text = [Text.Encoding]::Unicode.GetBytes([IO.File]::ReadAllText($Source))
    $zipped = Compress-Bytes $text
    $plain = [Text.Encoding]::ASCII.GetBytes('[[EPIINFO7_DATAPACKAGE]]' + [Convert]::ToBase64String([byte[]]([BitConverter]::GetBytes($text.Length) + $zipped)))
    $length = $plain.Length
}
$key = New-Object Security.Cryptography.Rfc2898DeriveBytes($Password, [Text.Encoding]::ASCII.GetBytes('JrudNkxXEzUj3Ij9KhHfzlZyonwVW45b'), 4)
$aes = New-Object Security.Cryptography.RijndaelManaged
$aes.Padding = 'PKCS7'; $aes.KeySize = 256; $aes.Mode = 'CBC'
$aes.Key = $key.GetBytes(32); $aes.IV = [Text.Encoding]::ASCII.GetBytes(':!0wn4f#;FHy>Yi;')
$file = [IO.File]::Create($Out)
$c = New-Object Security.Cryptography.CryptoStream($file, $aes.CreateEncryptor(), 'Write')
$c.Write($plain, 0, $length); $c.Close(); $file.Close()
