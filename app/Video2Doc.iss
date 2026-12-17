; -*- coding: utf-8 -*-
; 视频转文档 Video2Doc 安装包脚本（Inno Setup 6.5+）
;
; 编译（在项目根目录执行）：
;   "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" app\Video2Doc.iss
;
; 前提：已用 PyInstaller 生成 dist\Video2Doc\（见 app\Video2Doc.spec）。

#define MyAppName "视频转文档"
#define MyAppVersion "1.0.0"
#define MyAppExeName "Video2Doc.exe"
#define PayloadDir "..\dist\Video2Doc"

[Setup]
AppId={{2F5B7C41-9D3E-4A86-B0C7-6E1D8A3F5B92}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=Video2Doc
DefaultDirName={autopf}\Video2Doc
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
OutputDir=..\发布
OutputBaseFilename=视频转文档_安装版_v{#MyAppVersion}
SetupIconFile=assets\app_icon.ico
; 包体约 2.3GB（内置 Whisper 权重与 ffmpeg），用 LZMA 压缩
Compression=lzma
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
WizardStyle=modern
; 默认不需要管理员权限（装到当前用户目录），需要时可在安装向导里改
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
ShowLanguageDialog=no

[Languages]
Name: "ChineseSimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; 缺 WebView2 运行时（界面渲染组件）时先静默安装随包附带的官方引导程序（需联网）
Filename: "{app}\_internal\bin\webview2\MicrosoftEdgeWebView2Setup.exe"; \
    Parameters: "/silent /install"; \
    StatusMsg: "正在安装 Microsoft Edge WebView2 运行时（界面渲染组件）…"; \
    Flags: waituntilterminated; Check: NeedWebView2
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\logs"

[Code]
const
  WebView2Key = 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Key64 = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasWebView2InKey(const SubKey: String): Boolean;
var
  Version: String;
begin
  Result := False;
  if RegQueryStringValue(HKLM, SubKey, 'pv', Version) or
     RegQueryStringValue(HKCU, SubKey, 'pv', Version) then
  begin
    Result := (Version <> '') and (Version <> '0.0.0.0');
  end;
end;

function NeedWebView2: Boolean;
begin
  Result := not (HasWebView2InKey(WebView2Key) or HasWebView2InKey(WebView2Key64));
end;
