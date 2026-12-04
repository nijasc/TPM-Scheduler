"""nijasc-tpm: keeps TPM running, updated and reported on."""

__version__ = "2.11.0"  # x-release-please-version

APP_NAME = "nijasc-tpm"

# GitHub repository this tool is published in (used by the installer and self-update).
REPO = "nijasc/TPM-Scheduler"
REPO_URL = "https://github.com/" + REPO

# The program being supervised. Its source lives in this repository (tpm/) and every
# release here carries a build of it. The original is where it came from, and what
# is downloaded as long as no release here has a build.
TPM_REPO = REPO
TPM_SOURCE_URL = REPO_URL + "/tree/main/tpm"
TPM_UPSTREAM_REPO = "IcyHenryT/TPM-rewrite"

MIN_PYTHON = (3, 9)
