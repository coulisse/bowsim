; Inno Setup script; packaging/build.py passes Version, Source and IconFile.
[Setup]
AppId={{6F1A9C2E-4B7D-4E55-9A3B-B0E51A7C9D21}
AppName=BowSim
AppVersion={#Version}
AppPublisher=BowSim
AppPublisherURL=https://github.com/coulisse/bowsim
DefaultDirName={autopf}\BowSim
DefaultGroupName=BowSim
DisableProgramGroupPage=yes
; Installs for the current user without asking for an administrator; the setup lets you choose all users.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=BowSim-{#Version}-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\bowsim.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\BowSim"; Filename: "{app}\bowsim.exe"
Name: "{autodesktop}\BowSim"; Filename: "{app}\bowsim.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\bowsim.exe"; Description: "Start BowSim"; Flags: nowait postinstall skipifsilent
