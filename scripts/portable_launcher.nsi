!ifndef APP_VERSION
  !error "APP_VERSION required"
!endif
!ifndef NUMERIC_VERSION
  !error "NUMERIC_VERSION required"
!endif
!ifndef APP_ICON
  !error "APP_ICON required"
!endif
!ifndef OUTPUT_EXE
  !error "OUTPUT_EXE required"
!endif

Target amd64-unicode
Name "Lindoma ${APP_VERSION}"
OutFile "${OUTPUT_EXE}"
Icon "${APP_ICON}"
RequestExecutionLevel user
SilentInstall silent
CRCCheck force
SetCompressor zlib
VIProductVersion "${NUMERIC_VERSION}"
VIAddVersionKey "ProductName" "Lindoma"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "FileDescription" "Lindoma portable GUI launcher"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "LegalCopyright" "Swellzyo and contributors"
Section
  ; The gate sets BOTH flags; never hide an ordinary launch error.
  StrCpy $2 "0"
  ReadEnvStr $1 "LINDOMA_EXE_SMOKE"
  StrCmp $1 "1" 0 launch
  ReadEnvStr $1 "LINDOMA_GUI_SMOKE"
  StrCmp $1 "1" 0 launch
  StrCpy $2 "1"
launch:
  IfFileExists "$EXEDIR\python\pythonw.exe" 0 missing
  IfFileExists "$EXEDIR\src\lindoma\cli.py" 0 missing
  IfFileExists "$EXEDIR\vendor\site-packages\PyQt6\QtWidgets.pyd" 0 missing
  SetOutPath "$EXEDIR"
  ClearErrors
  ExecWait '"$EXEDIR\python\pythonw.exe" -X utf8 -m lindoma.cli --gui --portable "$EXEDIR\."' $0
  IfErrors failed
  SetErrorLevel $0
  StrCmp $0 0 done
  StrCmp $2 "1" done
  MessageBox MB_OK|MB_ICONSTOP "Lindoma exited with code $0. Run lindoma.bat in this folder for diagnostic output."
  Goto done
missing:
  SetErrorLevel 1
  StrCmp $2 "1" done
  MessageBox MB_OK|MB_ICONSTOP "Lindoma portable runtime is missing. Unpack the complete archive, then run Lindoma.exe."
  Goto done
failed:
  SetErrorLevel 1
  StrCmp $2 "1" done
  MessageBox MB_OK|MB_ICONSTOP "Could not start the bundled Windows Python."
done:
SectionEnd
