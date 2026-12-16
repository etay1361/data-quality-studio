"""The application's name and released version, shown in the sidebar, on Home, and in the PDF
report.

``APP_VERSION`` must equal ``version`` in pyproject.toml (a test checks it).
"""

from typing import Final

APP_NAME: Final = "Data Quality & Analysis Studio"
APP_VERSION: Final = "1.1.0"
VERSION_LABEL: Final = f"Version {APP_VERSION}"

# Tests that passed in the full automated suite for this version, shown on Home. Skipped and
# failed tests are not counted. Update it at each release from a complete, verified run of
# ``python -m pytest`` (see README, "Tests"); it is a recorded result, not computed at runtime.
VERIFIED_TESTS_PASSED: Final = 2555
