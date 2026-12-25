Target amd64-unicode
Name "Lindoma 0.5.0 GUI Test"
OutFile "../dist/Lindoma-Portable/Lindoma.exe"
Icon "../dist/Lindoma-Portable/Lindoma.ico"
RequestExecutionLevel user
SilentInstall silent
CRCCheck force
SetCompressor zlib
VIProductVersion "0.5.0.0"
VIAddVersionKey "ProductName" "Lindoma"
VIAddVersionKey "FileDescription" "Lindoma portable GUI launcher"
VIAddVersionKey "FileVersion" "0.5.0"
VIAddVersionKey "LegalCopyright" "Swellzyo and contributors"
Section
  IfFileExists "$EXEDIR\python\pythonw.exe" 0 missing
  IfFileExists "$EXEDIR\src\lindoma\cli.py" 0 missing
  IfFileExists "$EXEDIR\vendor\site-packages\PyQt6\*" 0 missing
  SetOutPath "$EXEDIR"
  ClearErrors
  ExecWait '"$EXEDIR\python\pythonw.exe" -X utf8 -m lindoma.cli --gui --portable "$EXEDIR\."' $0
  IfErrors failed
  StrCmp $0 0 done
  MessageBox MB_OK|MB_ICONSTOP "Lindoma exited with code $0. Run lindoma.bat in this folder for diagnostic output."
  SetErrorLevel $0
  Goto done
missing:
  MessageBox MB_OK|MB_ICONSTOP "Lindoma portable runtime is missing. Unpack the complete test build, then run Lindoma.exe."
  SetErrorLevel 1
  Goto done
failed:
  MessageBox MB_OK|MB_ICONSTOP "Could not start the bundled Windows Python."
  SetErrorLevel 1
done:
SectionEnd
