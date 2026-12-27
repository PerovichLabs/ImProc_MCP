# ImProc MCP server 0.1.0: what it holds and what was tested

This file was written before the release. The last changes to the server's code
are those under "After bf016418" below, for ImProc 1.4.1. Point 10 under
"Tested" and the page of the release say what was run with them.

## What it is

A Model Context Protocol server (stdio) for ImProc 1.4.1. It runs ImProc
through its documented command line, so the outputs and records are those of
ImProc, and it passes ImProc's exit codes and failures on unchanged. A series
is reported as converted only when ImProc's own record says it was verified.
The server's tools accept only paths inside the roots given at the start;
SECURITY.md names the exceptions.

Tools: `improc_environment`, `improc_new_config`, `improc_catalog`,
`improc_convert`, `improc_qa`, `improc_job_status`, `improc_job_result`,
`improc_list_jobs`, `improc_cancel_job`, `improc_verify_output`,
`improc_verify_series`, `improc_read_records`, `improc_check_sources`. See the README for each.

## ImProc version and how it is installed

The server is for ImProc 1.4.1 (tag `v1.4.1`; on PyPI as
`improc-microscopy==1.4.1`). ImProc before 1.4.1 converts some images wrongly
and still gives them the status `ok`: with a wrong pixel size and scale bar, for
example PALM images in Zeiss `.czi` files, with wrong pixels, for example
some tile scans in Leica `.lif` files, or with a wrong time and sometimes a wrong
date, as Zeiss `.lsm` images (the `KNOWN_ISSUES.md` of ImProc 1.4.1
names the cases). The server was made and tested with ImProc 1.3.1 and 1.4.0
first; it still runs them, and names the fault each time. Of the numbered
points under "Tested" only point 10 ran with 1.4.1: points 2 to 9 name the
version they ran with, and point 1 used a stand-in for ImProc. What else ran
with 1.4.1 is at the end of "After bf016418". What was run on a
workstation with the code of 1.4.0 before its release (points 7 and 8 below) ran
at commit `339616646e11aeae1f7e556bdfe558eeced92dc4` of ImProc or at one with
the same files, which still calls itself 1.3.1; continuous integration runs at
the tag. Every test listed under "Tested" below that names ImProc 1.3.0 ran with
the server as it was for ImProc 1.3.0.

- The documented install is a clone of ImProc at the tag with an
  editable install, into the environment made from ImProc's
  `environment-lmproc.yml`. Only this route puts the commit into ImProc's
  records (`run.log`, and `versions.git_commit` in each `conversion.json`).
  `git` must be on the `PATH` the server is started with.
- `requirements-improc.txt` names the same version on PyPI, for an install
  without a clone into the same environment (with `--no-deps`). The records
  then hold the version but no commit (`git None`).
  Continuous integration tests the same code installed from a wheel that is
  built from the clone, not the file from PyPI.

Java and Bio-Formats come from the environment file in both cases; pip alone
does not provide them.

## Tested

Points 1 and 2 ran on hosted continuous integration runners, Linux and
Windows; points 3 to 10 on Windows workstations.

The code for ImProc 1.3.0 was tested at commit
`ba0cb7facd7119b7b4bc461f795cbc8712ad4747b0608c985e2f1942395e7fd8`
(point 4). Every later change to the code is listed here. The last ones, under
"After bf016418", were tested at commit
`0590e0e974a2ed0c6bde2926886d34581b42208d9ca11be9fba9e29b2544f86a` (point 10).

Changes to the server's code after `ba0cb7fa`, for ImProc 1.3.1, under
"After 2e3d7437" for ImProc 1.4.0 too, and under "After bf016418" for ImProc
1.4.1. They were tested at commit
`38e30f014b9afdef3630918b1f4dec4363571656d94831db2af6b810d223e800` on two
Windows workstations with the Python code of ImProc 1.3.1 (every step
passed), except those under "After 38e30f01", "After 075df14d", "After
2e3d7437", "After 9aecd0b8", "After beb92337" and "After bf016418" below:

- `__init__.py`: the server is for ImProc 1.3.1. `improc_environment` reports
  another version as a problem; the server does not refuse it.
- `records.py`, `api.py`: the status `REFUSED_INCOMPLETE_SOURCE` is read and
  explained as an incomplete source file, not as a failed conversion. The
  answer of a catalogue or conversion job holds `source_check` and
  `plain_success`; `plain_success` is false when a series with status ok
  came from a source file marked "ends in zeros", "not closed" or
  "incomplete". `ok` and `exit_code` remain those of ImProc.
- `improc_read_records`: `source_check` in `overview`, `summary` and
  `series_status`; new values of `what`: `source_checks`, `failed_outputs`
  (the `_failed` folders), `superseded` (the `_superseded` folders).
- `improc_verify_output`: new argument `include_superseded`; the meaning of
  exit code 1 names a file that a later run moved.
- New tool `improc_check_sources`
  (`python -m lmproc.tools.check_sources <paths> [--counts]`, reads only).
- `server.py`: the tool descriptions and the instructions say the above.

After beb92337, the state that point 8 tested. How a job is started, what
`PATH` it gets and how files are opened did not change; the texts of answers
did, and `plain_success` in these cases:

- `exit_code_meaning` gives each reason for `plain_success` false beside exit
  code 0 behind `NOT A PLAIN SUCCESS`. Before, some stood there without these
  words (what the catalogue left out, an OME-TIFF that is gone) and some not at
  all (a source file that an earlier run refused, a table that cannot be read).
  In the test of point 8 the assistant named the two images without a date and
  wrongly said that they were no reason. The instructions of the server now ask
  for every reason.
- `plain_success` of a job whose own catalogue left images out stays false after
  a later run that did not make a new catalogue. Before, it became `null`,
  although the answer still named the images.
- `plain_success` was true after `render` or `analyse` without `convert` in
  some cases in which a series had no verified OME-TIFF of its own. It is now
  false when a run of ImProc 1.3.1 with `match`, `match_base` or `limit` selected a
  series which was never converted (`analyse`) or whose record is of another
  source file (both steps); ImProc 1.4.0 prints a line about such series, and the
  answer said false before. It is also false, with both versions, when only the
  lines of the console say that series were left out.
- `plain_success` is `null`, and no longer true, after any run with exit code 0
  when a conversion record lies outside the roots and nothing else shows that the
  run was no plain success: behind a session folder that is a link, or in a copied
  archive of which the catalogue was not made again.
- A source file that an earlier run found incomplete is said to have been
  incomplete then, not to be so now: it can have been copied again since, and
  only a run with `convert` looks at it.
- When a later run starts, or writes its tables, while an answer about an earlier
  job is made, the answer is made again as that of a job with a later run. Before,
  it could take what the later run left out, or a series that it had not finished,
  for that of the earlier job.
- ImProc 1.4.0 refuses `convert`, `render` and `analyse` without `catalog` in an
  archive that was copied or moved. `exit_code_meaning` repeats the line in which
  it says why and what to do. Before, it gave only the last line, which names
  `catalogue_of_another_place` and no more.
- The tests check in every answer about a job that each reason is marked, and
  continuous integration that ImProc has the version that the job is for.

After bf016418, the state that point 9 tested:

- The server is for ImProc 1.4.1. `improc_environment` answers `ok` false for
  every other version, also for 1.3.1 and 1.4.0, which it accepted before; for a
  version before 1.4.1 it says what that version gets wrong. No version is refused.
- The answer about each run gives the version of ImProc that made it, from the
  first line of the run (`improc_version`). For a version before 1.4.1 it holds
  `improc_version_problem`, and `plain_success` is false. So a client that never
  asked `improc_environment` is told too.
- `improc_read_records` gives the version of ImProc that wrote each record, and
  counts the images with status `ok` that an ImProc before 1.4.1 converted
  (`converted_by_earlier_version`): they can be wrong.
- ImProc 1.4.1 names images of an earlier version whose pixel size it finds to be
  wrong and which it has not converted again (status `WRONG_PIXEL_SIZE`). For most
  formats it can find them only after a catalogue step of its own.
  `exit_code_meaning` says then that they must not be used, also while their record
  still says `ok`. After a run of a part of the series, a note says how many of the
  others an earlier version converted.
- ImProc 1.4.1 draws no scale bar by the catalogue of an earlier version: it
  refuses `render`, `analyse` and `report` without `catalog` then, and
  `exit_code_meaning` repeats its line. The status
  `REFUSED_CUT_PHOTO` of a photo of a slide has an explanation of its own.
- When the console output of a run cannot be read at the moment in which the
  answer looks for the version, for warnings or for series that were left out,
  `plain_success` is `null` and `console_note` says why. Before, the note could be
  missing.
- `improc_verify_series` says beside exit code 0 that an ImProc before 1.4.1 can
  confirm an image that is wrong.
- A series whose record says `ok` and whose OME-TIFF has another number of bytes
  than the record says, for example after a copy that was stopped, has the status
  `OUTPUT_CHANGED` and is not counted as verified, whatever the version of ImProc
  is. `improc_qa` names the new reasons for its exit code 1.
- An image whose source file was changed or replaced after the conversion:
  `exit_code_meaning` says so after `render`, `analyse` and `report`
  (`SOURCE FILES CHANGED`), and after `report` the image has the status
  `RECORD_OF_ANOTHER_SOURCE` instead of `ok`, until it is converted again or the
  first file is back.
- A folder in the sources that ImProc did not search because it is a link or lies
  inside `output_root` is under `folders_not_read`. `improc_new_config` refuses a
  source folder inside `output_root`.
- `photos_of_slides_left_out` names the photos of slides in `.czi` files of which
  ImProc 1.4.1 makes no image. A run without the step `catalog` also says how many
  series ImProc held back for want of an acquisition date.
- `improc_read_records` reads the table `earlier_images.csv` of ImProc 1.4.1
  (`what=earlier_images`): images of an earlier run that have another folder or
  name now, and whether the new image is there. `exit_code_meaning` repeats the
  line in which ImProc says that it could not replace this table.
- The answers of `improc_check_sources`, `improc_verify_series` and `improc_qa`
  hold the lines of ImProc that limit their result, under `warnings`.
- An incomplete source file is explained as cut short or without a file that
  belongs to it: ImProc 1.4.1 refuses both.
- ImProc 1.4.1 also refuses a whole `.vsi` file without `.ets` files that holds
  several pictures, because Bio-Formats would not give them as they are. It has
  the same status and other words; the answers say that a new copy does not help
  then, and to do what the reason says.
- When the console of a run that crashed names the library `jxrjava`, the answer
  points to known issue 257 of ImProc 1.4.1 (damaged `.czi` files with JPEG XR).
- A record that ImProc writes in the first second of a job counts for that job.
- `NOTICE` is in the package and in the Claude Desktop extension.
- ImProc 1.4.1 checks every file of a `.czi` recording that was divided into
  several, and names the damaged one in its words. The answers then say that every
  file of the recording is to be compared, that what is missing can be anywhere in
  the image, and that an image of such a recording by an earlier version can be
  black in part although its record says `complete`.
- The tests with the real ImProc run with 1.4.1, 1.4.0 and 1.3.1. A new one
  converts a made-up `.czi` file and reads the pixel size from the OME-TIFF: right
  with 1.4.1; ten times too large with the others, whose answers must say so.
  Another one goes on with 1.4.1 where 1.4.0 had converted two such images and a
  Leica file: the wrong ones are named, one is converted again, and one whose
  source file is gone is marked and counted as failed. A third one looks in the
  code of ImProc 1.4.1 for the words by which the server knows a line or an entry.

After 9aecd0b8, the state that point 7 tested. How a job is started and how
the server opens files did not change:

- On Windows every command of ImProc, and every question to its Python, gets
  the `PATH` that the activation of its conda environment would give: the
  folders of the environment, in the order of conda, before all others. The
  NumPy of the environment calculates with MKL, whose OpenMP library
  (`libiomp5md.dll` of conda-forge) passes its calls on to `libomp.dll`, and
  that is looked for on the `PATH`. When it was not there, or when another
  program had one of the same name, the first calculation with matrices ended
  the process with 0xC06D007F: the fits and figures of the step `analyse`, for
  every kind of image. Cataloguing, converting and rendering were not
  concerned, nor was an environment whose NumPy comes from PyPI. The runners of
  the continuous integration have a `libomp.dll` of LLVM on their `PATH`, so
  the fault did not show there. Python environments that are not of conda and
  other systems get the `PATH` as it is.
- `improc_environment` lets ImProc's Python do a small calculation with
  matrices, in a process of its own (`matrix_calculation_works`). A crash
  there is a problem, and `ok` is false. Before, it said `ok` for an
  environment in which `analyse` crashed.
- `exit_code_meaning` begins with `CRASHED`, `KILLED` or `STOPPED FROM
  OUTSIDE` when the operating system ended the process, and gives the code as
  Windows writes it, or the signal. Of a run it says what to do, and says so
  when the run ended before it had written its manifests; of a check, that this
  is not a result. Before, it said only that ImProc does not document the code.
- A run that ended with exit code 1 although ImProc gave no reason: the answer
  says that Java ended it, when Java said so, or else that it was most likely
  stopped from outside (the Task Manager of Windows gives this code). Before,
  it said that an item had failed.
- `improc_verify_output` names the last run with `force` on the folder also
  when it crashed before it had written its manifests, and not only when it was
  stopped; no longer when a later run of ImProc 1.4.0 has listed its files.
- Tests with the real ImProc: a public file with fluorescence lifetimes is
  converted, rendered and analysed, and checked with `improc_verify_output`
  and `improc_qa`. On Windows the server is given a `PATH` without LLVM and
  with another library named `libomp.dll`. With the server of point 7 this test
  fails there with 0xC06D007F, for both versions of ImProc.

After 2e3d7437, the state that point 6 tested. How the server opens files did
not change, and how it starts jobs only for a start that Windows refuses; what
it says did. Tested against the tests'
stand-in for ImProc and by comparing the answers with what the real ImProc
1.3.1 and the code of 1.4.0 did in the same made-up cases, on Linux; the page
of the release says what was run since:

- The server is for ImProc 1.4.0 too. `improc_environment` gives a list,
  `improc_versions_expected` (before: `improc_version_expected`).
- `start` in the answer about a job says first whether the job
  `goes_on_without_the_client`. A way of starting that was tried and not used
  is under `tried_before_and_not_used` (before: `problems`). In the test with
  Claude Desktop (point 6) the old words were read as if closing the client
  would stop the job, although it goes on then. Of a job that has ended it no
  longer says that it goes on.
- When Windows refuses the call through Windows Management Instrumentation,
  the job is started as an ordinary child process, as the README says. Before,
  only a return value other than 0 led there; a call that was refused outright
  could end in an error, without a job.
- A job that never reported is lost after 300 s, and the answer says so. It
  said "more than 30 s" before.
- A series whose record says `ok` and whose OME-TIFF is not there gets the
  status `OUTPUT_MISSING` and is not counted as verified. Before, it was.
- Warnings of ImProc that its exit code does not count (lines `WARNING` of a
  run) are in the answer under `warnings`, and `plain_success` is false (not for
  the warning about Java memory when no series failed). Before, a run that named images as wrong could read as a plain success. ImProc 1.4.0
  gives such lines for images that an earlier version made.
- A run of `render` or `analyse` without `convert` is no plain success when
  series were left out because they have no verified OME-TIFF. Before, the
  answer did not say so.
- A warning in the record of a series with status `ok` is under
  `source_check.converted_with_a_warning`, and `plain_success` is false.
- `REFUSED_SUSPECT_SOURCE` (ImProc 1.4.0 with `convert.on_suspect_source:
  refuse`) is explained as a refused file and not as a crash, under
  `source_check.refused_suspect`; also when ImProc keeps the outputs of an
  earlier run, which only its console lines tell.
- `series_with_too_long_paths`: series that ImProc 1.4.0 holds back because of
  the length of an output path. `plain_success` is false.
- The meanings of `FAILED_NOT_CONVERTED` and `NO_RECORD` are right for both
  versions: ImProc 1.4.0 writes a record, with the error, where 1.3.1 writes
  none.
- `unreadable_source_files`: the text says to read the reason of ImProc first,
  because 1.4.0 says there what to do, and reasons are cut at 1,500 characters
  instead of 500.
- A record of another source file or series is recognized whatever its status
  is. A path that was recorded on Windows is compared rightly on Linux.
- `exit_code_meaning` repeats the last line of ImProc, which names the steps
  that failed, and knows exit code 130 (stopped from outside).
- `improc_verify_output` gives the lines `NOTE:` of ImProc 1.4.0 about a run
  that was stopped (`console_notes`). For ImProc 1.3.1, which has no such line,
  it names the job when the run was one of this server with `force`.
- The meaning of the exit codes of `improc_qa` says what ImProc 1.3.1 does not
  look at.

After 075df14d, the state that point 5 tested (tested against the tests'
stand-in for ImProc, on hosted runners with Linux and Windows, and at commit
2e3d7437 on a workstation, point 6):

- Windows does not open a file for the instant in which another process gives
  it its name, or for as long as a program such as a virus scanner has it for
  itself. A question about a job in the instant in which it ended was then
  answered with an error (`PermissionError`) instead of the result, in 4 of
  525 jobs of the server's tests (point 5). The server now reads every file of
  a job and of ImProc in a way that a change of its name does not disturb, and
  asks again for up to 2 s when it is refused. For the same reason ImProc can
  now move a record aside while the server reads it, which Windows refused
  before.
- A conversion record that stays closed or is damaged gets the status
  `RECORD_UNREADABLE` with the reason (`record_error`) and is not counted as
  verified. `plain_success` is then `null`, unless something else shows already
  that it is false. A job whose own record stays closed gives an error that
  says so, never a result. A record that was written between two looks at it is
  no longer called unreadable.
- When the console output or `run.log` of a job stays closed, the answer keeps
  its state, exit code and counts, and `console_note` or `run_log_note` says
  what is missing. `improc_verify_output` says so when it could not look for
  OME-TIFFs that no manifest lists.
- A process that watches a job and cannot open the job's record says so at
  once. Before, the job was shown as `running` for 300 s and then as `lost`.
- A job without a first report is still shown as `running` for up to 300 s.
  The note now says that it can also have ended before that report.

After 38e30f01 (tested against the tests' stand-in for ImProc and, where it
says "real", also on Linux with the real ImProc 1.3.1; on a workstation as
point 5 says):

Counts of a run (`api.py`, `records.py`, `_runjob.py`)

- While a job is running, `series.verified_ok`, `not_verified` and
  `by_status` count only the conversion records written since it started
  (real). Older records are in `records_of_earlier_runs`; series without a
  record in `no_record_yet`; series whose earlier output was moved aside and
  not yet replaced in `waiting_output_moved_aside`. After the end every
  record counts, and `records_written_by_this_job` holds the new ones.
- The times in the records are whole seconds. For a record of the second in
  which the job started, the time of its file decides. (At b96534d6 a record
  of that second always counted as the job's own.)
- The tables `catalog_files.csv`, `access_denied.csv` and
  `source_checks.csv` of an earlier run are not reported as findings of a
  job that has not written its own. The job record holds the time and size
  of the tables before and after the run for this.
- A job whose `work_dir` was used by a later run says so (`later_run`), and
  the `plain_success` of a job with exit code 0 is then `null`: not known any
  more. Its exit code and its lines of `run.log` stay its own; when no line
  of the log is known to be of the job, because the file was removed or
  replaced since, `run_log_note` says so. A later job that ran nothing, for
  example for want of Java, does not count as a run.
- An incomplete source file is named from the table of the last run and from
  the conversion records, a newer record before the table. `SOURCE
  INCOMPLETE` stands in the meaning of exit code 1 only when a record or a
  line of this job says that it refused a file; a note says which files only
  an earlier run found incomplete.
- A series without a record after a run can have failed with an error for
  which ImProc writes none (a full disk). The answer says so, and
  `improc_read_records` with `what=run_log` and `name=ERROR` gives the lines.
- Records of ImProc 1.3.0 or earlier hold no check of the source file. The
  last check of the file (`source_checks.csv`) then counts, as in ImProc's
  own report.
- A record of another source file or series under the same output name gets
  the status `RECORD_OF_ANOTHER_SOURCE` and is not counted as verified.
- `improc_read_records` names a job that is running (`running_job`). With a
  status as `name`, `what=series_status` still counts all series.

Files and images that the catalogue leaves out (`api.py`, `records.py`)

- `series_without_a_date`: images for which the file gives no acquisition
  date (real). ImProc holds them back unless the configuration says
  `undated.action: convert`, and does not count them in its exit code (0, or 1
  when nothing else can be converted). Before, nothing in the answer named
  them and `plain_success` was true; it is now false.
- `source_files_taken_for_thumbnails`: files in which ImProc finds only small
  8-bit colour images, which it does not convert (real). `plain_success` is
  false.
- `series_left_out`: the number of single series that a rule leaves out, by
  action.
- `files_left_out`: the number of files that ImProc never converts, by class
  and ending: formats it does not take, TIFF files and duplicates (real).
- `unreadable_source_files`: files that ImProc could not open, with
  `improc_check_sources` as the next step (real). A file without any image
  series is no longer among them; it is in
  `source_files_without_image_series`.
- `source_files_without_pixel_data`: files whose pixel files are missing.
  ImProc's exit code does not count them. `plain_success` is false, also when
  a file of the same name elsewhere in the sources is marked for conversion
  (`converted_copy`): that can be another image.
- `folders_not_read`: source folders that are not there or not readable.

Checks that did not run or did not end (`api.py`)

- When the Python that is to run ImProc has no ImProc, or does not work, a
  tool that would run it refuses and says so. Before, `improc_verify_output`
  and `improc_check_sources` ended with exit code 1, which reads as a failed
  check. ImProc is not looked for in the folder the server was started in.
- Exit code 1 of a check counts as its result only when the console has the
  line with which ImProc gives it. Without that line the check stopped before
  its end (an error of Python, or a process ended from outside), and the
  answer says that this is not a result. `improc_verify_series` is the
  exception: ImProc can end it in this way when the OME-TIFF is damaged or cut
  short, and the answer says "not verified" (real).
- `improc_verify_output` names OME-TIFFs that no manifest in the folder lists
  (`ome_tiffs_not_checked`), for example of a run that was stopped before it
  wrote its manifest, and says when a run was at work on the folder during the
  check.
- The meanings of the exit codes of the four checks say what each code
  covers (read in the source of ImProc 1.3.1). Exit code 1 of
  `improc_verify_series` can be metadata only; exit code 1 of `improc_qa`
  after the default steps means that nothing was checked; exit code 2 of
  `improc_verify_output` can come after a part of the files was checked.
- The description of `improc_verify_output` said that failed outputs are in
  no manifest. They are listed and hashed like all others (real).

Jobs (`_runjob.py`, `jobs.py`, `api.py`)

- A job that does not report while its command still runs is shown as `lost`
  with `command_still_runs`, and can be cancelled. An attempt to stop a
  command is repeated until it has ended.
- The age of a report is taken from its text, not from the time of the file.
- The answer about a stopped run with `force` says that only another run
  with `force` replaces the series it did not reach.
- `improc_qa` is refused while a run is going on in the same `work_dir`.
- The ids of jobs sort in the order in which they were started, also within
  one second. One damaged job record no longer stops the work on the others.
- `improc_new_config` refuses a time zone that ImProc's Python does not know,
  and leaves no unfilled template behind when it fails. On Windows it also
  works for a path with letters outside the code page of the system (point 5).

Answers (`api.py`, `records.py`, `server.py`)

- An answer holds at most about 40,000 characters. Tables and long records
  come in parts with `next_offset`; the lists in the answer about a job are
  cut and their totals are not. Before, 50 rows of `catalog_series` came to
  170,000 characters, which Claude Code does not pass on to a model.
- Every tool has a title and hints (reads only, may replace, stays on this
  computer), which clients use to decide when to ask.
- A file that cannot be read gives an error with its reason. A table that
  ImProc is writing at that moment is not given in part.
- The instructions of the server were longer than the 2,048 characters that
  Claude Code passes on. They are now shorter; a test keeps them so.
- A configuration with `analysis_config` is refused unless it has a line
  `output_root` under `analysis`: the folder for the outputs of the analysis
  could otherwise come from a file that this server does not check.
- The tool descriptions and the instructions say all of this.

Tests

- The test of a heartbeat that cannot be written no longer depends on the
  speed of the computer: its command ends when the process that watches it
  has tried three times. Tests that look at a run while it goes on hold the
  stand-in at a chosen point.
- Continuous integration runs the tests with the real ImProc twice, with
  ImProc installed from the clone at the tag and from a wheel built from it.
  `IMPROC_MCP_REAL_COMMIT` says which commit the records must name (`none`
  for the wheel).

1. The server's own tests against a stand-in for ImProc (no Java needed),
   with Python 3.11 and 3.13, and the same tests in ImProc's environment.
   The tests with the real ImProc are skipped here, and the three tests of
   a Python without ImProc are skipped in ImProc's environment.
2. The real ImProc 1.3.0, in the environment built from
   `environment-lmproc.yml` at the tag (Python 3.11, Bio-Formats 8.0.0,
   OpenJDK 17), driven through the MCP Python SDK client over stdio, on one
   small public Leica LIF file with 3 series (2 MB): 10 tests passed on both
   systems. They cover
   - `improc_environment` (versions, Java and Bio-Formats found);
   - `improc_new_config`;
   - `improc_catalog`, `improc_convert`, `improc_job_status` and
     `improc_job_result`: 3 series converted, each verified by ImProc;
   - `improc_read_records`: run log, series list, the conversion record with
     the commit of the tag;
   - `improc_verify_output` and `improc_verify_series` (43 checks, 0 failed),
     and that an output file changed afterwards is reported as a failure;
   - `improc_cancel_job` on a running conversion, and that the next run on
     the same work folder is then not refused;
   - a job that goes on and finishes after the client is closed, with
     `start.method` in `job.json`. On the Windows runner the method was
     `wmi`; the breakaway start is refused there. On Linux it was `session`.

3. A Windows workstation, at commit
   `99063134448b68b5a1ecade4f225f6c31cb791fe790878e44af8a0eeb3a20380`,
   with the real ImProc 1.3.0 and real public vendor files: 5 files with 19
   series, through the MCP Python SDK client and a plain stdio client, 29
   jobs, all started through WMI. Every test that could run passed:
   - a job went on and finished after the client was closed
     (`start.method` `wmi`), 19 of 19 series verified;
   - a second server was refused a job on a work folder in use;
   - a work folder with a path of 287 characters converted, with
     `LongPathsEnabled` = 1.

4. The same workstation again, at commit
   `ba0cb7facd7119b7b4bc461f795cbc8712ad4747b0608c985e2f1942395e7fd8`,
   with ImProc 1.3.0 (tag `v1.3.0`) and the MCP Python SDK 2.4.1. Every step
   passed:
   - a mapped drive letter is kept in the answer, in the configuration and
     in ImProc's records; the conversion from it converted 2 of 2 series and
     the output verified;
   - paths in the forms `\\?\X:\...` and `\\?\UNC\...` are accepted and
     written without the prefix;
   - a junction that leads outside the roots is refused (exit code 3); a
     junction that stays inside is accepted and shown with its own path;
   - with a root given as a mapped drive letter, the root and the state
     folder are shown as given;
   - a job started through the SDK client went on after the client was
     closed: 19 of 19 series, exit code 0, `start.method` `wmi`, the first
     line of `run.log` 4 s after the call;
   - the server's tests: 39 passed, 12 skipped without the real ImProc; with
     it 49 passed, 2 skipped (no right to make symbolic links; the test of
     an environment without ImProc, because ImProc is installed there).

   The start time of up to 300 s (below) was part of this commit, but a
   start that slow did not occur on the workstation.

5. A Windows workstation, at commit
   `075df14d6c9f32554c2c1b9bb518492d9af72bb5820d12ee4e9a1414b37835c5`,
   with ImProc 1.3.1 from PyPI and real public vendor files, through the MCP
   Python SDK client. The answers were as expected:
   - a run of 7 series went on after the client was closed (`start.method`
     `wmi`) and all 7 were verified. The two images of the set without an
     acquisition date were named, and `plain_success` was false;
   - a source file that was cut short, one that ends in zeros, one that was
     replaced since the last run, an output that did not pass, and a `.vsi`
     whose `.ets` file was cut short;
   - the state of a job during a forced second run, and of the job before it;
   - a conversion through a junction, and folders named with letters outside
     the code page of the system;
   - WMI refused, simulated: the job was started as an ordinary child process,
     the answer said so, and the job ended with the client. A new server
     showed it as `running` until the 300 s were over, then as `lost`.

   The server's own tests found the fault described under "After 075df14d":
   132 passed and 14 skipped without the real ImProc; with it, two runs of
   146 tests ended with 1 and with 3 failed tests, all with this error.

6. The same workstation as in point 5, at commit
   `2e3d7437d892399af7d4894cf36bbf15d4231d449adcc18f99d3c7e376c499cb`,
   with ImProc 1.3.1 from PyPI. Every step passed:
   - the fault of point 5 did not come back: a test made for it had 8,044
     errors in 32,483 reads with the server of point 5 and none in 99,291
     reads with this one, and five runs of the server's tests with the real
     ImProc ended with 173 passed and 4 skipped each (163 passed and 14
     skipped without it);
   - a run of 7 series went on after the client was closed, 7 of 7 verified;
   - folders and files named with German and Chinese letters: converted and
     verified;
   - WMI refused, simulated: the job was started as an ordinary child process,
     the answer said so, and it ended with the client. It was shown as
     `running` with a note as long as it had not reported, then as `lost`;
   - Claude Desktop 19.56994.1.0 with the extension file: the extension was
     installed, a conversion of 7 series was started from a chat, Claude
     Desktop was closed while it ran, and the job ended with exit code 0 and 7
     of 7 series verified. It was found again after the next start. The job
     had only about 2 s to go when Claude Desktop was closed; the run through
     the SDK client is the one with a wide margin. After the installation the
     extension was off until it was switched on by hand.

7. The same workstation, at commit
   `9aecd0b82e1853409413596b969caf6547cc10b7fcf901aabb33ce2a561e50f5`, with
   ImProc 1.3.1 from PyPI and with the code of 1.4.0 before its release:
   - with each, a run of 7 series went on after the client was closed
     (`start.method` `wmi`), 7 of 7 verified;
   - WMI refused, simulated: the job was started as an ordinary child process
     and said so;
   - the server's tests: 214 passed and 4 skipped with the code of 1.4.0, and
     the 10 tests with the real ImProc passed with 1.3.1 too;
   - Claude Desktop 20.3155.1.0 with the extension file: a run of
     `catalog,convert,render,analyse,report` went on after Claude Desktop was closed.
     Its 7 series were converted and rendered, and then the process crashed in
     `analyse` (exit code 3228369023), 85 s after Claude Desktop was closed.
     The same run ended with exit code 0 when the server was started with the
     `PATH` of the activated environment. The fault is described under "After
     9aecd0b8".

8. The same workstation, at commit
   `beb92337adcf0621f4db23f2bbfdc2231e63e972a4b95a0d186dea33d27d55dd`, with
   ImProc 1.3.1 from PyPI and with the code of 1.4.0 before its release. No
   environment was activated, and every step passed:
   - the control, the same calculation in the same window without the server,
     still crashed with 0xC06D007F; `improc_environment` right after it said
     `matrix_calculation_works` true, `ok` true and no problems;
   - with the code of 1.4.0 a run of `catalog,convert,render,analyse,report`
     ended with exit code 0, 7 of 7 series converted and analysed, and
     `improc_verify_output` found all 259 listed files unchanged;
   - the 12 tests with the real ImProc passed with 1.4.0 and with 1.3.1;
   - Claude Desktop 20.3155.1.0 with the extension file: the same steps,
     started from a chat. Claude Desktop was closed 12 s after the start; the job
     ended 3 min 35 s later with exit code 0, 7 of 7 series analysed, 259 files
     unchanged. The extension was installed without a warning and was off
     until it was switched on by hand, as in points 6 and 7.

9. The same workstation, at commit
   `bf016418c8342fa189e8df69df83e9005dcdfe8a617679826887f3a5682e0de3`, with
   ImProc 1.4.0 from PyPI. No environment was activated, and every step passed:
   - `improc_environment` named ImProc 1.4.0 and no problems;
   - a run of `catalog,convert,render,analyse,report` ended with exit code 0, 7
     of 7 series converted and analysed, and `improc_verify_output` found all
     259 listed files unchanged. `plain_success` was false, and the answer
     marked both reasons: a source file that ends in zeros, and two images
     without an acquisition date;
   - asked again about the finished run of point 8, the server gave the same
     values, and its text now marks both reasons;
   - the 13 tests with the real ImProc passed with 1.4.0 and with 1.3.1, both
     from PyPI.
   Claude Desktop was not used again at this commit.

10. The same workstation, at commit
    `0590e0e974a2ed0c6bde2926886d34581b42208d9ca11be9fba9e29b2544f86a`, with
    ImProc 1.4.1 from PyPI. No environment was activated, and every step passed:
    - `improc_environment` named ImProc 1.4.1 and no problems;
    - asked again about the finished run of point 9, the server gave the same
      values, and now said that ImProc 1.4.0 made them, an earlier version that
      converts some images wrongly;
    - in the output folder of point 9, `render` alone was refused by ImProc
      1.4.1 (exit code 1), because 1.4.0 had written the catalogue, and the answer
      said so. A run of `catalog,convert,render,analyse,report` then ended with
      exit code 0: ImProc converted one of the 7 series again (a Zeiss `.lsm` file,
      to which 1.4.0 had given a wrong time), kept six, and confirmed the pixel
      size of all 7 by a second reading of the file;
    - the same steps in a new folder ended with exit code 0, 7 of 7 series
      converted and analysed, and the pixel size of all 7 was confirmed too;
    - `improc_verify_output` found all 259 listed files unchanged, in both folders;
    - the 17 tests with the real ImProc passed with 1.4.1, also those that go on
      with the output of 1.4.0; with 1.3.1, 15 passed and 2 were skipped because
      they need 1.4.1.
    Claude Desktop was not used again at this commit.

### Found by the run with the real ImProc and corrected

- On Windows the first start of a job took about 30 s. The server showed a
  job without a heartbeat as `lost` after 30 s, so a job that was running was
  shown as lost. A job that has not yet reported is now shown as `running`
  with a note for up to 300 s; after its first heartbeat the limit of 30 s
  applies as before.

### Found by the workstation test and corrected

- A path on a mapped drive letter was written into the configuration as its
  network path, and a path through a junction or link as its target. Paths
  are now written and shown as given (made absolute and normalized); the
  resolved path is used only for the check against the roots.
- A path in the `\\?\` form inside a root was refused as outside the roots.
  The prefix (also `\\?\UNC\`) is now removed before the check.
- A junction that leads out of a root is refused; this now has a test that
  runs on Windows without a special right.

## Not tested

- Desktop client applications other than Claude Desktop with the extension
  file on Windows (points 6 to 8). The MCP Python SDK client, a plain stdio client
  and, on Linux, Claude Code 2.1.357 and the MCP Inspector 2.20.0 were used;
  VS Code, Cursor and the configuration file of Claude Desktop were not tried,
  and their configuration examples follow their documentation.
- Claude Desktop with the last changes to the code. It was used at the commit
  of point 8; after it only what the answers say changed.
- Windows systems where WMI process creation is forbidden by policy. It was
  simulated (point 5), and a call that WMI refuses is made by a test on
  Windows. If neither the breakaway nor the WMI start works, the job is started as a
  child, `job.json` says so, and the job ends when the client is closed.
- Windows with `LongPathsEnabled` = 0: paths over 260 characters may fail
  without a clear reason. The `\\?\` prefix is removed by the server, so it
  does not help there.
- A drive that was mapped in another session than the one the server runs
  in.
- A conversion from a configuration that holds paths in the `\\?\` form.
- Removable drives, as source, output or state folder.
- Large files, files with many series, and long conversions (hours). The
  hosted runners read two Leica LIF files only.
- `jobs` above 1.
- `improc_convert` with the render and analyse steps, and `improc_qa` after
  them, on more than a few files: the tests use one lifetime file, on Linux
  and Windows. They were run by hand on Linux with one small file and with
  made-up `.czi` files; the steps, without `improc_qa`, also with the 7 series of
  points 7 to 10 on Linux, and six times with them on a workstation (point 7,
  with the `PATH` of the activated environment, and points 8 to 10, with nothing
  activated). The report step ran with the real ImProc
  only in runs made by hand; the tests run it against the stand-in.
- The conversion of a real `.ims` file, and real `.oif` files at all.
- macOS.

## Known limits

- ImProc writes no output path of more than 250 characters, on every system
  and also with `LongPathsEnabled` = 1: exit code 1, and `run.log` says by how
  much `output_root` must be shortened (real, on Linux). ImProc 1.3.1 then
  converts nothing; since 1.4.0 it converts the other series.
- One job at a time on a work folder; a second one is refused.
- A job that is `lost` may still be running; the lock file in the work
  folder tells.
- The server holds no state besides the job folders in its state folder.
