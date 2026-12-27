; Doubao Prompt Enhancer Windows 安装包构建脚本（Inno Setup 6）
; 用法：
;   1. 先运行 .\build.ps1 生成 dist\DoubaoPromptEnhancer.exe
;   2. 打开 Inno Setup Compiler 或运行：iscc installer\setup.iss
;   3. 输出安装包：dist\DoubaoPromptEnhancer-Setup-v3.7.0.exe

#define MyAppName "Doubao Prompt Enhancer"
#define MyAppVersion "3.7.0"
#define MyAppPublisher "XTU-Mathman"
#define MyAppURL "https://github.com/XTU-Mathman/doubao-prompt-enhancer"
#define MyAppExeName "DoubaoPromptEnhancer.exe"

[Setup]
AppId={{8F6E2A1D-5B94-4C7A-9F21-2D8C7A1B3E40}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
OutputDir=..\dist
OutputBaseFilename=DoubaoPromptEnhancer-Setup-v{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; 可选代码签名：有 EV/OV 证书时取消注释并在 CI 注入 Signtool 参数
; SignTool=mysigntool $f

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加图标："; Flags: unchecked
Name: "autostart"; Description: "开机自动启动（静默驻留系统托盘）"; GroupDescription: "启动选项："; Flags: unchecked

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "DoubaoPromptEnhancer"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent
