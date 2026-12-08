import sys
import os

# Явно указываем путь к библиотекам вашего venv
sys.path.insert(0, '/home/c/cm458001/ahh/venv/lib/python3.10/site-packages')
# Путь к папке с app.py
sys.path.insert(0, '/home/c/cm458001/ahh/public_html')

from app import app as application