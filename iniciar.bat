@echo off
chcp 65001 >nul
title PapelVivo
cd /d %~dp0
py -3 run.py
if errorlevel 1 python run.py
