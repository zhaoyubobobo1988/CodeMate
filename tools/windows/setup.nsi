Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "x64.nsh"
!define UNINSTALL "Software\Microsoft\Windows\CurrentVersion\Uninstall\CodeMate"
Name "CodeMate"
OutFile "CodeMate-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\CodeMate"
SetCompressor zlib
VIProductVersion "0.1.3.0"
VIAddVersionKey "ProductName" "CodeMate"
VIAddVersionKey "FileDescription" "CodeMate 安装程序"
VIAddVersionKey "FileVersion" "0.1.3"
VIAddVersionKey "LegalCopyright" "CodeMate"

!define MUI_ICON "CodeMate.ico"
!define MUI_UNICON "CodeMate.ico"
!define MUI_WELCOMEPAGE_TITLE "安装 CodeMate"
!define MUI_WELCOMEPAGE_TEXT "安装到当前用户的电脑账户，并创建桌面和开始菜单快捷方式。$\r$\n$\r$\n首次打开时，可以选择本机 Codex、官方 API 或第三方 LLM 服务。"
!define MUI_WELCOMEPAGE_TITLE_3LINES
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\CodeMate.exe"
!define MUI_FINISHPAGE_RUN_TEXT "打开 CodeMate"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

!macro CheckClosed
  System::Call 'kernel32::OpenMutexW(i 0x100000, i 0, w "Local\CodeMate.Desktop") p.r0'
  ${If} $0 != 0
    System::Call 'kernel32::CloseHandle(p r0)'
    MessageBox MB_ICONEXCLAMATION|MB_OK "请先退出 CodeMate，再继续操作。" /SD IDOK
    Abort
  ${EndIf}
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONEXCLAMATION|MB_OK "请使用 64 位 Windows。" /SD IDOK
    Abort
  ${EndIf}
  !insertmacro CheckClosed
FunctionEnd

Function un.onInit
  !insertmacro CheckClosed
FunctionEnd

Section
  SetOutPath "$INSTDIR"
  File /r "CodeMate\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\CodeMate.lnk" "$INSTDIR\CodeMate.exe"
  CreateShortcut "$SMPROGRAMS\CodeMate.lnk" "$INSTDIR\CodeMate.exe"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayName" "CodeMate"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayIcon" "$INSTDIR\CodeMate.exe"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayVersion" "0.1.3"
  WriteRegStr HKCU "${UNINSTALL}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTALL}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\CodeMate.lnk"
  Delete "$SMPROGRAMS\CodeMate.lnk"
  DeleteRegKey HKCU "${UNINSTALL}"
  !include "remove-files.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
