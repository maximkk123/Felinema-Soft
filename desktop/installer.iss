#define AppVersion "0.9.3"
#ifndef ReleaseId
  #error ReleaseId must be supplied by desktop.build after manifest verification
#endif
[Setup]
AppId={{4317F7B9-9DB3-4F04-9EF8-B569543BF6B5}
AppName=Felinema
AppVersion={#AppVersion}
AppPublisher=Felinema
DefaultDirName={localappdata}\Programs\Felinema
DefaultGroupName=Felinema
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Felinema-{#AppVersion}-Windows-x64-Setup
SetupIconFile=felinema.ico
UninstallDisplayIcon={app}\releases\{#ReleaseId}\Felinema.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; Flags: unchecked
[Files]
Source: "..\dist\Felinema\*"; DestDir: "{app}\releases\{#ReleaseId}"; Flags: onlyifdoesntexist recursesubdirs createallsubdirs
[Icons]
Name: "{group}\Felinema"; Filename: "{app}\releases\{#ReleaseId}\Felinema.exe"
Name: "{autodesktop}\Felinema"; Filename: "{app}\releases\{#ReleaseId}\Felinema.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\releases\{#ReleaseId}\Felinema.exe"; Description: "Запустить Felinema"; Flags: nowait postinstall skipifsilent
; User data is stored in %LOCALAPPDATA%\Felinema, never inside {app}.
; No [UninstallDelete] rule may target user projects, keys, queue, or logs.
