; Installer AutoApply (Inno Setup 6). Terpasang per pengguna, tanpa hak administrator.
; Isian & data pengguna ada di %LOCALAPPDATA%\AutoApply dan tidak ikut terhapus saat uninstall.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6C0C4F0B-6E0B-4A53-9C53-0B5E2B7D8A11}
AppName=AutoApply
AppVersion={#AppVersion}
AppPublisher=AutoApply
DefaultDirName={localappdata}\Programs\AutoApply
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=AutoApply-Setup
SetupIconFile=autoapply.ico
UninstallDisplayIcon={app}\AutoApply.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\AutoApply\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\AutoApply"; Filename: "{app}\AutoApply.exe"
Name: "{autodesktop}\AutoApply"; Filename: "{app}\AutoApply.exe"

[Run]
Filename: "{app}\AutoApply.exe"; Description: "Buka AutoApply sekarang"; Flags: nowait postinstall skipifsilent
