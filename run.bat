@echo off
REM Launch the Claude Usage Widget with no console window.
REM pythonw.exe comes with the standard python.org install of Python 3.
start "" pythonw "%~dp0claude_usage_widget.pyw"
