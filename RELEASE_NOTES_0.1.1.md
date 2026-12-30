# ImProc MCP server 0.1.1: what changed since 0.1.0

This file is written while 0.1.1 is prepared. It is not released. The server is
for ImProc 1.4.1, as 0.1.0 is, and
[RELEASE_NOTES_0.1.0.md](RELEASE_NOTES_0.1.0.md) still holds for everything that
is not named here.

## Changes to the answers

- `improc_environment` and the answer about a run of `improc_convert` that has
  ended with exit code 0 or 1 hold `citation`: the reference to ImProc, with the
  version that is installed or, for a run, the version that the run itself
  printed. The images that a run kept from an earlier one can be of another
  version; the answer says so, and that the record of each image names it.
- A job records the version of the server that started it
  (`improc_mcp_version`). A job that 0.1.0 started holds none, and the answer
  then names no version of the server.
- When ImProc could not use a table of hashes, for example because it was open
  in another program, and compared the files all the same, its line is given under
  `warnings`, and it alone no longer makes `plain_success` false.

- When the catalogue of ImProc says that two source files hold the same pixels and
  state different pixel sizes, the answers name them under `other_pixel_sizes`,
  and `plain_success` is false after every run on that catalogue. ImProc 1.4.1
  does not record this.

No tool, argument, exit code or status changed.

## Tested

With the stand-in for ImProc, and with the real ImProc 1.4.1 on Linux
(`tests/`). Continuous integration runs both on Linux and Windows.

## Not tested

- On a workstation. The code of 0.1.0 was; see its release notes, point 10.
- What the release notes of 0.1.0 name under "Not tested".
