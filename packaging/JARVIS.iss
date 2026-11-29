#define AppName "Neo (Beta)"
#define AppVersion "0.1.21-beta"
#define AppPublisher "Jspark-Makes"
#define AppExeName "Neo.exe"
#define AppSource "..\dist\Neo"
[Setup]
AppId={{661E9A25-4C81-4938-9E28-C7E62F14F70B}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\Neo
DefaultGroupName=Neo
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
OutputDir=..\dist\installer
OutputBaseFilename=Neo-Setup-{#AppVersion}
SetupIconFile=..\config\neo.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter={#AppExeName}
RestartApplications=yes
DisableProgramGroupPage=yes
Uninstallable=yes
[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"
[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\Neo"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\Neo"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon; WorkingDir: "{app}"
[Run]
Filename: "{app}\{#AppExeName}"; Parameters: "--enable-autostart"; Flags: runhidden waituntilterminated
Filename: "{app}\{#AppExeName}"; Description: "Launch Neo"; Flags: postinstall nowait skipifsilent
