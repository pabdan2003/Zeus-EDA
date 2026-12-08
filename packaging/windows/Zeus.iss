#define AppName "Zeus"
#define AppPublisher "Pablo Alfaro"
#define AppURL "https://github.com/pabdan2003/Zeus-EDA"
#define AppExeName "Zeus.exe"

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{D8EE967C-FAFE-47AF-8F75-CDD9ACBECC1F}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={localappdata}\Programs\Zeus
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=Zeus-{#AppVersion}-Windows-x64-Setup
SetupIconFile=..\..\assets\zeus.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
WizardImageFile=..\..\assets\windows-installer-sidebar.bmp
WizardSmallImageFile=..\..\assets\windows-installer-small.bmp
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[InstallDelete]
Type: files; Name: "{app}\Moon.exe"
Type: files; Name: "{autoprograms}\Moon.lnk"
Type: files; Name: "{autodesktop}\Moon.lnk"

[Files]
Source: "..\..\dist\Zeus\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

Source: "..\..\assets\zeus-circuit.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Zeus"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\Zeus"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\.csin"; ValueType: string; ValueName: ""; ValueData: "Zeus.Circuit"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\Zeus.Circuit"; ValueType: string; ValueName: ""; ValueData: "Zeus Circuit"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Zeus.Circuit\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\zeus-circuit.ico,0"
Root: HKCU; Subkey: "Software\Classes\Zeus.Circuit\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%1"""

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch Zeus"; Flags: nowait postinstall skipifsilent
