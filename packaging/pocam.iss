; Installationsprogrammet för Windows (Inno Setup 6).
;   iscc /DVersion=2.9 packaging\pocam.iss
; Installeras för den inloggade användaren, ingen administratör behövs.
#ifndef Version
  #error Ange /DVersion=
#endif
[Setup]
AppId={{6B0E7C1D-52B5-4B0B-9C55-3018CA3D0CA1}
AppName=POcam
AppVersion={#Version}
AppVerName=POcam {#Version}
AppPublisher=POcam
DefaultDirName={autopf}\POcam
DefaultGroupName=POcam
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=POcam-{#Version}-Windows-installera
SetupIconFile=..\cnccam\gui\assets\pocam.ico
UninstallDisplayIcon={app}\POcam.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes
CloseApplications=yes

[Languages]
#if FileExists(CompilerPath + "Languages\Swedish.isl")
Name: "sv"; MessagesFile: "compiler:Languages\Swedish.isl"
#endif
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Filer från förra versionen som inte finns längre ska inte ligga kvar
Type: filesandordirs; Name: "{app}\_internal"
; Den äldre installationen med Python (till och med 2.8). Bara det som den lade dit.
; Inställningar och verktyg ligger i %USERPROFILE%\.cnccam och rörs aldrig.
Type: filesandordirs; Name: "{localappdata}\POcam\venv"; Check: OldInstall
Type: filesandordirs; Name: "{localappdata}\POcam\tests"; Check: OldInstall
Type: filesandordirs; Name: "{localappdata}\POcam\examples"; Check: OldInstall
Type: files; Name: "{localappdata}\POcam\*.bat"; Check: OldInstall
Type: files; Name: "{localappdata}\POcam\installera_windows.ps1"; Check: OldInstall
Type: files; Name: "{localappdata}\POcam\README.md"; Check: OldInstall
Type: files; Name: "{localappdata}\POcam\requirements.txt"; Check: OldInstall
Type: files; Name: "{localappdata}\POcam\main.py"; Check: OldInstall
Type: filesandordirs; Name: "{localappdata}\POcam\cnccam"; Check: OldInstall
Type: dirifempty; Name: "{localappdata}\POcam"
Type: files; Name: "{userprograms}\POcam\*.lnk"
Type: files; Name: "{userdesktop}\POcam.lnk"

[Files]
Source: "..\dist\POcam\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\POcam"; Filename: "{app}\POcam.exe"
Name: "{group}\Låtsas-CNC (testa Skicka)"; Filename: "{app}\POcam.exe"; Parameters: "--lats-cnc"
Name: "{group}\{cm:UninstallProgram,POcam}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\POcam"; Filename: "{app}\POcam.exe"; Tasks: desktopicon

[Registry]
; Den äldre installationens rad under Inställningar > Appar
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\POcam"; Flags: deletekey dontcreatekey
; Dubbelklick på en projektfil öppnar POcam
Root: HKCU; Subkey: "Software\Classes\.cncp"; ValueType: string; ValueData: "POcam.projekt"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\POcam.projekt"; ValueType: string; ValueData: "POcam-projekt"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\POcam.projekt\DefaultIcon"; ValueType: string; ValueData: "{app}\POcam.exe,0"
Root: HKCU; Subkey: "Software\Classes\POcam.projekt\shell\open\command"; ValueType: string; ValueData: """{app}\POcam.exe"" ""%1"""

[Run]
Filename: "{app}\POcam.exe"; Description: "{cm:LaunchProgram,POcam}"; Flags: nowait postinstall skipifsilent

[Code]
function OldInstall: Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\POcam\installera_windows.ps1')) or
            FileExists(ExpandConstant('{localappdata}\POcam\cnccam\__init__.py'));
end;
