"""The application's name and released version, shown in the sidebar and the PDF report.

``APP_VERSION`` must equal ``version`` in pyproject.toml (a test checks it).
"""

from typing import Final

APP_NAME: Final = "Data Quality & Analysis Studio"
APP_VERSION: Final = "1.0.0"
VERSION_LABEL: Final = f"Version {APP_VERSION}"
