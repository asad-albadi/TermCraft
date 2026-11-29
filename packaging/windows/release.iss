[Setup]
AppName=TermCraft
AppVersion={#AppVersion}
AppPublisher=TermCraft
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
DisableProgramGroupPage=yes
CloseApplications=no
OutputBaseFilename={#OutputName}
OutputDir={#OutputDir}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#Payload}\TermCraft.ico

#ifdef Portable
AppId=TermCraft-Portable-{#AppVersion}-x86_64
DefaultDirName={localappdata}\TermCraft Portable {#AppVersion}
Uninstallable=no
CreateUninstallRegKey=no
UsePreviousAppDir=no

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Run]
Filename: "{app}\harbor-workspace.exe"; WorkingDir: "{app}"; Description: "Open TermCraft"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if DirExists(ExpandConstant('{app}')) or FileExists(ExpandConstant('{app}')) then
    Result := 'Choose a new folder for the portable package.';
end;
#else
#define AppPath "{localappdata}\Programs\TermCraft\" + AppVersion + "-x86_64"
#define SetupPath "{localappdata}\Programs\TermCraft\Setup-" + AppVersion + "-x86_64"
AppId=TermCraft-Setup-{#AppVersion}-x86_64
DefaultDirName={#SetupPath}
DisableDirPage=yes
UsePreviousAppDir=no
UninstallDisplayName=TermCraft {#AppVersion} (x64)
UninstallDisplayIcon={#AppPath}\TermCraft.ico
LicenseFile={#Payload}\LICENSE

[Files]
Source: "{#Payload}\*"; DestDir: "{tmp}\payload"; Flags: recursesubdirs createallsubdirs dontcopy noencryption
Source: "{#Payload}\install-per-user.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\PACKAGE-MANIFEST.json"; DestDir: "{app}"; Flags: ignoreversion

[Run]
Filename: "{#AppPath}\harbor-workspace.exe"; WorkingDir: "{#AppPath}"; Description: "Open TermCraft"; Flags: nowait postinstall skipifsilent

[Code]
var
  Installed, Completed: Boolean;

function RunPackage(const Directory, Action: String): Boolean;
var
  Script, Manifest, Command: String;
  ExitCode: Integer;
begin
  Result := False;
  Script := Directory + '\install-per-user.ps1';
  Manifest := Directory + '\PACKAGE-MANIFEST.json';
  if not FileExists(Script) or not FileExists(Manifest) then
    Exit;
  if (CompareText(GetSHA256OfFile(Script), '{#ScriptHash}') <> 0) or
     (CompareText(GetSHA256OfFile(Manifest), '{#ManifestHash}') <> 0) then
    Exit;
  { Use the inbox SDK modules even when Setup was launched from PowerShell 7. }
  StringChangeEx(Script, '''', '''''', True);
  Command := '$env:PSModulePath = Join-Path $PSHOME ''Modules''; & ''' + Script + ''' -Action ' + Action;
  Result := ExecAndLogOutput(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + Command + '"',
    Directory, SW_SHOWNORMAL, ewWaitUntilTerminated, ExitCode, nil) and (ExitCode = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := 'TermCraft could not install. Check for an existing copy of this version or its Start menu shortcut.';
  if CompareText(ExpandConstant('{app}'), ExpandConstant('{#SetupPath}')) <> 0 then
    Exit;
  if DirExists(ExpandConstant('{app}')) or FileExists(ExpandConstant('{app}')) then
    Exit;
  ExtractTemporaryFiles('{tmp}\payload\*');
  Installed := RunPackage(ExpandConstant('{tmp}\payload'), 'Install');
  if Installed then
    Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssDone then
    Completed := True;
end;

procedure DeinitializeSetup;
begin
  if Installed and not Completed then
    RunPackage(ExpandConstant('{tmp}\payload'), 'Uninstall');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    if not RunPackage(ExpandConstant('{app}'), 'Uninstall') then
      RaiseException('TermCraft could not uninstall. Move additional program files out of the installation and remove owned integration in TermCraft Tools.');
end;
#endif
