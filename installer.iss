; Ultimate Library Plus installer (Inno Setup 6 or 7). Run build_installer.bat; no need to open this file.
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "Ultimate Library Plus"
#define AppExe "UltimateLibraryPlus.exe"

[Setup]
; Fixed AppId: keep it across versions so new installs upgrade the old one
AppId={{7F3C2A9E-5B14-4D8A-9C61-2E0B7A4D1F35}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Hai Pham
; per-user install, no administrator rights needed
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=installer
OutputBaseFilename=UltimateLibraryPlus-Setup-{#AppVersion}
SetupIconFile=app.ico
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
#if FileExists(AddBackslash(SourcePath) + "LICENSE")
LicenseFile=LICENSE
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; remove old libraries before updating so no stale files remain
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\UltimateLibraryPlus\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#if FileExists(AddBackslash(SourcePath) + "LICENSE")
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
#endif

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

; Settings / playlists / cache live in %APPDATA%\UltimateLibraryPlus: uninstall does NOT delete them.
