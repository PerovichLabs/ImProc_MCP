# SPDX-License-Identifier: Apache-2.0
"""improc_mcp -- a Model Context Protocol server that runs ImProc through its command line."""

__version__ = "0.1.1"

# The version of ImProc this server is for. The server runs whatever ImProc is installed beside it and refuses
# none; improc_environment answers ok: false for every other version and says why.
IMPROC_VERSIONS = ("1.4.2",)
# Earlier versions the server was tested with too: their outputs can still be read, checked and gone on with.
EARLIER_VERSIONS = ("1.3.1", "1.4.0", "1.4.1")
