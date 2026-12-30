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

- ImProc 1.4.1 takes two source files with the same pixels for copies without a
  word when they state different pixel sizes, and two long `.oir` recordings when
  only the first file is the same. One of the two is converted, and it can be the
  wrong one. 0.1.0 called such a run a plain success. The answers now name these
  files under `other_pixel_sizes` and `recordings_in_doubt`, found in the tables
  of the catalogue, and `plain_success` is false after every run on it.
- `series_status` gives for each image what ImProc recorded of its second reader
  (`second_decode`, `second_decode_reason`), the counts have
  `second_decode_of_verified_ok`, and `improc_environment` names the packages that
  ImProc lacks for it (`second_readers_missing`).
- With exit code 2 of a run `exit_code_meaning` ends with ImProc's own reason.
- The answers also name copies of which ImProc did not compare the pixel size
  (`pixel_sizes_not_compared`, two `.oif` or `.vsi` files with equal pixel files),
  and `plain_success` is false.
- A run of `convert` is no plain success any more when a series that it selected
  has no verified OME-TIFF at the time of the question, for example because the
  output folder was moved. Before, only a missing file beside its record counted.
- Two configurations with one `output_root` can replace each other's images. A
  record of another source file of the same name no longer counts as the image of
  the series, and the run that replaced it says so
  (`replaced_images_of_other_sources`).
- `what=conversion_log` and `what=report_table` say when that table was written and
  how many conversion records are newer. The pixel sizes in it can be out of date.
- After `render` the answer names the pictures without a scale bar
  (`pngs_without_scale_bar`), and after an image was converted again it says that
  the earlier pictures and tables were moved aside. `what=overview` names images in
  `output_root` that the catalogue does not list.
- The texts about `match`, `match_base`, `limit`, `run_log`, exit code 130, a stop
  that was not carried out yet and files in `_superseded` were wrong or could be
  misread, and are corrected.
- A run without the step `catalog` is no plain success when the earlier catalogue that it uses lacks source files or folders that
  could not be opened or searched. The answer says how many; before, it said nothing.

- The answer of `improc_qa` with exit code 0 now says what the check of ImProc 1.4.1 does not
  notice: a source file that is gone or cut short since the run, and a missing
  table beside a figure, in `meta/` or in the work folder.
- A line that begins with `WARNING:` in the output of a check is given under `warnings`. 0.1.0 left it in
  `console_tail` only.
- When a run is stopped during `render` or `analyse`, the answer says that the
  converted images stay and that these steps have to be run again.

No tool, argument, exit code or status changed.

## Tested

With the stand-in for ImProc, and with the real ImProc 1.4.1 on Linux
(`tests/`). Continuous integration runs both on Linux and Windows.

## Not tested

- On a workstation. The code of 0.1.0 was; see its release notes, point 10.
- What the release notes of 0.1.0 name under "Not tested".
