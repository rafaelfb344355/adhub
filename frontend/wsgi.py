"""Ponto de entrada WSGI do frontend (Gunicorn): gunicorn wsgi:app"""
from app import app  # noqa: F401
