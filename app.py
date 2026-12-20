"""Compatibility entry point for the NovaPay wallet service.

The implementation now lives under the monorepo-style service folder, but the root app
module remains present so the existing local scripts, SAM packaging, and tests keep
working without path churn.
"""

from services.wallet_api.app import app as app
from services.wallet_api.app import lambda_handler as lambda_handler

__all__ = ["app", "lambda_handler"]

if __name__ == "__main__":
    import os

    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8080")))
