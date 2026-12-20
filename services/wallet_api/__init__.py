"""Wallet API service package for NovaPay."""

from .app import app as app
from .app import lambda_handler as lambda_handler

__all__ = ["app", "lambda_handler"]
