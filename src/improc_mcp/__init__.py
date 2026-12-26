# SPDX-License-Identifier: Apache-2.0
"""improc_mcp -- a Model Context Protocol server that runs ImProc through its command line."""

__version__ = "0.1.0rc1"

# The versions of ImProc this server was written for. The server runs whatever ImProc is installed beside
# it and reports a different version; it does not refuse it.
IMPROC_VERSIONS = ("1.3.1", "1.4.0")
