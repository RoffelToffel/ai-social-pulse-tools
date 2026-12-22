#!/usr/bin/env python3
"""Alter Name von tools/mail_history.py (Historie aus dem Google-Archiv und von Brevo). Bleibt, damit bestehende Aufrufe weiter laufen."""
import os
import runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mail_history.py"), run_name="__main__")
