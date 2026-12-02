#define MyAppName "MARK 2 PRO"
#define MyAppVersion "10.4.4-HF1"
#define MyAppPublisher "TechnoInvest / Herman Batts"
#define MyAppExeName "Mark2PRO.exe"
[Setup]
AppId={{A120FE8E-75A3-45AE-8D8A-5D0A1B9D9401}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\MARK 2 PRO
DefaultGroupName={#MyAppName}
OutputDir=installer_output
OutputBaseFilename=MARK_2_PRO_Setup_v10_4_4_HF1_CLIENT
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
[Files]
Source: "dist\Mark2PRO\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Ярлыки:"; Flags: unchecked
[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Запустить {#MyAppName}"; Flags: nowait postinstall skipifsilent
