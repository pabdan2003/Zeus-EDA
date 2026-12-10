#define AppName "NODALAB"
#define AppPublisher "Pablo Alfaro"
#define AppURL "https://github.com/pabdan2003/nodalab"
#define AppExeName "NODALAB.exe"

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
DefaultDirName={localappdata}\Programs\NODALAB
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=NODALAB-{#AppVersion}-Windows-x64-Setup
SetupIconFile=..\..\assets\nodalab.ico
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

[Files]
Source: "..\..\dist\NODALAB\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

Source: "..\..\assets\nodalab-circuit.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\assets\nodalab-pcb.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\NODALAB"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\NODALAB"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Classes\.csin"; ValueType: string; ValueName: ""; ValueData: "NODALAB.Circuit"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\NODALAB.Circuit"; ValueType: string; ValueName: ""; ValueData: "NODALAB Circuit"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\NODALAB.Circuit\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\nodalab-circuit.ico,0"
Root: HKCU; Subkey: "Software\Classes\NODALAB.Circuit\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%1"""
Root: HKCU; Subkey: "Software\Classes\.kpcb"; ValueType: string; ValueName: ""; ValueData: "NODALAB.PCB"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\NODALAB.PCB"; ValueType: string; ValueName: ""; ValueData: "NODALAB PCB"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\NODALAB.PCB\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\nodalab-pcb.ico,0"
Root: HKCU; Subkey: "Software\Classes\NODALAB.PCB\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%1"""

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch NODALAB"; Flags: nowait postinstall skipifsilent
