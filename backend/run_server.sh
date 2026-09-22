#!/bin/bash
cd "$(dirname "$0")/.." || exit 1
export PYTHONPATH="$PWD"
python backend/main.py
