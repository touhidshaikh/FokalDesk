; Inno Setup 6.  iscc /DVersion=0.4.0 windows\installer.iss   (run from the pc folder, after build.ps1 has filled dist)
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{7B0B9F0C-6D3E-4B58-9C55-F0CA1DE5C0DE}
AppName=FokalDesk
AppVersion={#Version}
DefaultDirName={autopf}\FokalDesk
DefaultGroupName=FokalDesk
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\dist
OutputBaseFilename=FokalDesk-{#Version}-windows-setup
SetupIconFile=..\packaging\fokaldesk.ico
UninstallDisplayIcon={app}\FokalDesk.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked
Name: phonecams; Description: "A camera for each phone, for using two phones at once"; Flags: unchecked
Name: path; Description: "Let me run fokaldesk-cli from a terminal"; Flags: unchecked

[Files]
Source: "..\dist\FokalDesk\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "camera\LICENSE-softcam.txt"; DestDir: "{app}\licences"
; An app may still hold an old camera DLL open, so replacing it can wait for a restart.
Source: "..\dist\camera\fokaldesk_camera64.dll"; DestDir: "{app}\camera"; Flags: regserver 64bit restartreplace uninsrestartdelete ignoreversion
Source: "..\dist\camera\fokaldesk_clean64.dll"; DestDir: "{app}\camera"; Flags: regserver 64bit restartreplace uninsrestartdelete ignoreversion
Source: "..\dist\camera\fokaldesk_camera32.dll"; DestDir: "{app}\camera"; Flags: regserver 32bit restartreplace uninsrestartdelete ignoreversion
Source: "..\dist\camera\fokaldesk_clean32.dll"; DestDir: "{app}\camera"; Flags: regserver 32bit restartreplace uninsrestartdelete ignoreversion
Source: "..\dist\camera\fokaldesk_phone164.dll"; DestDir: "{app}\camera"; Flags: regserver 64bit restartreplace uninsrestartdelete ignoreversion; Tasks: phonecams
Source: "..\dist\camera\fokaldesk_phone264.dll"; DestDir: "{app}\camera"; Flags: regserver 64bit restartreplace uninsrestartdelete ignoreversion; Tasks: phonecams
Source: "..\dist\camera\fokaldesk_phone132.dll"; DestDir: "{app}\camera"; Flags: regserver 32bit restartreplace uninsrestartdelete ignoreversion; Tasks: phonecams
Source: "..\dist\camera\fokaldesk_phone232.dll"; DestDir: "{app}\camera"; Flags: regserver 32bit restartreplace uninsrestartdelete ignoreversion; Tasks: phonecams

[Icons]
Name: "{group}\FokalDesk"; Filename: "{app}\FokalDesk.exe"
Name: "{autodesktop}\FokalDesk"; Filename: "{app}\FokalDesk.exe"; Tasks: desktopicon

[Registry]
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Tasks: path; Check: NotOnPath

[Run]
Filename: "{app}\FokalDesk.exe"; Description: "Open FokalDesk"; Flags: nowait postinstall skipifsilent

[Code]
function NotOnPath: Boolean;
var
  P: string;
begin
  if not RegQueryStringValue(HKLM, 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment', 'Path', P) then
    P := '';
  Result := Pos(';' + Uppercase(ExpandConstant('{app}')) + ';', ';' + Uppercase(P) + ';') = 0;
end;
