; The build passes OUTPUT, ICON, VERSION and FILE_VERSION (four numbers).
Unicode true
!include FileFunc.nsh

Name "Lindoma"
OutFile "${OUTPUT}"
Icon "${ICON}"
RequestExecutionLevel user
SilentInstall silent
VIProductVersion "${FILE_VERSION}"
VIAddVersionKey ProductName "Lindoma"
VIAddVersionKey ProductVersion "${VERSION}"
VIAddVersionKey FileDescription "Lindoma"
VIAddVersionKey FileVersion "${VERSION}"
VIAddVersionKey LegalCopyright "Swellzyo and contributors"

Section
  ${GetParameters} $1
  ClearErrors
  ; In the root of a drive $EXEDIR ends with a backslash, which would escape the quote.
  ExecWait '"$EXEDIR\python\pythonw.exe" -X utf8 -m lindoma.cli --gui --portable "$EXEDIR\." $1' $0
  IfErrors 0 started
  SetErrorLevel 1
  MessageBox MB_OK|MB_ICONSTOP "Не найден Python в папке Lindoma. Распакуйте архив целиком и запустите Lindoma.exe снова.$\n$\nPython is missing from the Lindoma folder. Unpack the whole archive and start Lindoma.exe again."
  Quit
started:
  SetErrorLevel $0
  StrCmp $0 0 done
  MessageBox MB_OK|MB_ICONSTOP "Lindoma завершилась с ошибкой $0. Запустите lindoma.bat в этой же папке, чтобы увидеть причину.$\n$\nLindoma stopped with error $0. Run lindoma.bat in the same folder to see the reason."
done:
SectionEnd
