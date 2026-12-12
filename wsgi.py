"""Ponto de entrada WSGI do BACKEND (Gunicorn): gunicorn wsgi:app"""
from app import create_app

app = create_app()
