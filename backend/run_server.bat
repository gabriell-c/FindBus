@echo off
:: Alinhado ao run_server.sh: sempre opera a partir da RAIZ do projeto
:: (duplo clique entra em backend\ sem cwd = raiz) e PYTHONPATH = raiz.
:: (o antigo set "PYTHONPATH=%~dp0..\.." apontava o PAI da raiz — off-by-one;
::  e a ausência de cd fazia `python backend/main.py` falhar a partir de backend\)
cd /d "%~dp0.."
set "PYTHONPATH=%CD%"
python backend/main.py
