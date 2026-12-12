; 租房管家 Windows 安装包（Inno Setup 6.5+，中文向导）
; 构建：ISCC.exe /DMyAppVersion=1.1.0 /DMyAppVersion4=1.1.0.0 installer\rentmgr.iss
; 依赖：..\dist\租房管家_桌面版\（PyInstaller 产物）
;       vendor\MicrosoftEdgeWebView2RuntimeInstallerX64.exe（离线 WebView2 运行时）
; 安装过程不访问网络；WebView2 只在系统缺失时从安装包内静默安装。

#ifndef MyAppVersion
  #define MyAppVersion "1.1.0-dev"
#endif
#ifndef MyAppVersion4
  #define MyAppVersion4 "1.1.0.0"
#endif

#define MyAppName "租房管家"
#define MyAppPublisher "租房管家"
#define MyAppExeName "租房管家.exe"
#define MyBuildDir "..\dist\租房管家_桌面版"

[Setup]
AppId={{8F4B2C1E-9A3D-4E7B-8C5F-2D6A1B0C3E4F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableDirPage=no
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename=RentManager-Setup-{#MyAppVersion}_x64
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
VersionInfoVersion={#MyAppVersion4}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoProductName={#MyAppName}
InfoBeforeFile=安装说明.txt

[Languages]
Name: "zh"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
Name: "startmenu"; Description: "创建开始菜单快捷方式"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "{#MyBuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "安装说明.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\notify_config.example.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\使用说明.txt"; DestDir: "{app}\docs"; Flags: ignoreversion
; 离线 WebView2 standalone 安装器：不压缩（本身已是压缩包），安装时解压到临时目录。
Source: "vendor\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall nocompression

Source: "..\docs\RentManager-Guide.pdf"; DestDir: "{app}\docs"; DestName: "租房管家使用说明书.pdf"; Flags: ignoreversion

[Icons]
Name: "{group}\租房管家使用说明书"; Filename: "{app}\docs\租房管家使用说明书.pdf"; Tasks: startmenu
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: startmenu
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"; Tasks: startmenu
Name: "{commondesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; 仅当系统没有 WebView2 时才静默安装安装包内置的运行时；不联网。
Filename: "{tmp}\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; Parameters: "/silent /install"; StatusMsg: "正在安装 WebView2 运行环境（约 1-2 分钟）..."; Flags: runhidden waituntilterminated; Check: NeedsWebView2
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
function HasWebView2In(const BaseDir: String): Boolean;
var
  FindRec: TFindRec;
  SubDir: String;
begin
  Result := False;
  if not FindFirst(BaseDir + '\*', FindRec) then
    Exit;
  try
    repeat
      { 16 = FILE_ATTRIBUTE_DIRECTORY }
      if (FindRec.Attributes and 16) <> 0 then
      begin
        if (FindRec.Name <> '.') and (FindRec.Name <> '..') then
        begin
          SubDir := BaseDir + '\' + FindRec.Name;
          if FileExists(SubDir + '\msedgewebview2.exe') then
          begin
            Result := True;
            Exit;
          end;
        end;
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

function WebView2Installed: Boolean;
begin
  Result :=
    HasWebView2In(ExpandConstant('{commonpf32}\Microsoft\EdgeWebView\Application')) or
    HasWebView2In(ExpandConstant('{commonpf}\Microsoft\EdgeWebView\Application')) or
    HasWebView2In(ExpandConstant('{localappdata}\Microsoft\EdgeWebView\Application'));
end;

function NeedsWebView2: Boolean;
begin
  Result := not WebView2Installed;
end;
