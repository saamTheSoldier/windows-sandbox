@echo off
rem Runs once as SYSTEM at the end of Windows Setup, before the first logon.
rem Installs the VirtIO drivers package and the QEMU guest agent from the
rem VirtIO ISO. Every later step runs from the host through the guest agent.
setlocal
set LOG=%WINDIR%\Setup\Scripts\wsb-setupcomplete.log
echo [%DATE% %TIME%] SetupComplete start >> "%LOG%"
set VIRTIO=
for %%d in (D E F G H I J) do if exist %%d:\virtio-win-gt-x64.msi set VIRTIO=%%d:
if "%VIRTIO%"=="" (
  echo VirtIO media not found >> "%LOG%"
  exit /b 1
)
echo VirtIO media at %VIRTIO% >> "%LOG%"
msiexec.exe /i "%VIRTIO%\virtio-win-gt-x64.msi" /qn /norestart /l*v "%WINDIR%\Setup\Scripts\virtio-gt.log"
echo virtio-win-gt exit %ERRORLEVEL% >> "%LOG%"
msiexec.exe /i "%VIRTIO%\guest-agent\qemu-ga-x86_64.msi" /qn /norestart /l*v "%WINDIR%\Setup\Scripts\qemu-ga.log"
echo qemu-ga exit %ERRORLEVEL% >> "%LOG%"
sc.exe config QEMU-GA start= auto >> "%LOG%" 2>&1
sc.exe start QEMU-GA >> "%LOG%" 2>&1
echo [%DATE% %TIME%] SetupComplete done >> "%LOG%"
endlocal
exit /b 0
