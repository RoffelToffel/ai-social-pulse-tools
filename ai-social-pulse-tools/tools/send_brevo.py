#!/usr/bin/env python3
"""Alter Name von tools/send_mail.py (Versand über Google mit Brevo als Reserve). Bleibt, damit bestehende Aufrufe weiter laufen."""
import os
import runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "send_mail.py"), run_name="__main__")
