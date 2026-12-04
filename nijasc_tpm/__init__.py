"""nijasc-tpm: keeps TPM (IcyHenryT/TPM-rewrite) running, updated and reported on."""

__version__ = "2.0.0"  # x-release-please-version

APP_NAME = "nijasc-tpm"

# GitHub repository this tool is published in (used by the installer and self-update).
REPO = "nijasc/TPM-Scheduler"
REPO_URL = "https://github.com/" + REPO

# The program being supervised.
TPM_REPO = "IcyHenryT/TPM-rewrite"

MIN_PYTHON = (3, 9)
