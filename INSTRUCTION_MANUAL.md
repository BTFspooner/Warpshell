# WarpShell V2 Alpha Instruction Manual

This manual explains how to use WarpShell Workbench as a visual Papyrus workflow tool.

WarpShell has three core ideas:

1. A command run is saved as a tick.
2. A tick list is a timeline.
3. A branch is an alternate timeline from an earlier tick.

Profiles and recipes sit on top of those ideas. They let you save command sequences such as "clean output, compile scripts, list results" and run them again later.

## 1. Starting WarpShell

Use:

```text
Launch WarpShell V2 Alpha.bat
```

The launcher sets up the package-local sample workspace and opens the GUI.

Use the launcher for normal testing. Do not start with `python warpshell\warp_gui.py` unless you intentionally want WarpShell to use your real `%USERPROFILE%\.warp` folder instead of the shipped sample data.

## 2. Live Execution And Replay

WarpShell can either run commands live or replay saved output.

Live execution:

- runs commands on your machine
- may create files or change build output
- records new or updated ticks
- shows a red activity dot

Replay Logs:

- shows saved stdout/stderr from existing ticks
- does not run commands
- does not create ticks
- does not create branches
- shows a green activity dot

When nothing is running, the activity dot is hidden.

## 3. Top Toolbar

The top toolbar is always visible.

`Refresh`

Reloads saved sessions and profiles from disk.

`New Session`

Creates a blank timeline. Use this when you want to start a fresh workflow manually from the Live Shell.

`Stop`

Stops the active live run or active log replay. During live execution, WarpShell asks the running process to terminate.

`Halt on error`

When enabled, recipe/profile/tick-range runs stop on the first non-zero exit code. This is useful for compiler workflows because a failed compile should usually stop the rest of the pipeline.

Status text on the right shows what WarpShell is doing.

## 4. Branch History

Branch History is the left panel.

It lists saved sessions and branches:

- top-level rows are normal sessions
- indented rows are branches
- branches can nest under other branches

Selecting a row loads that timeline into the tick table. Branch History does not execute commands by itself.

Controls:

- `Delete`: move the selected session/branch JSON file into `sample_warp_home/deleted`
- `Delete` key: same as the button

Deleted sessions are not permanently destroyed. They are moved to the deleted folder so you can inspect or recover them manually.

## 5. Tick Timeline

The tick timeline is the top-middle panel.

Each row shows:

- tick number
- exit code
- duration in seconds
- command text

Tick numbering starts at 1.

Selecting a tick shows that tick's saved output in the output panel.

Controls:

- `Rewind`: show saved output from tick 1 through the selected tick.
- `Replay Logs`: replay saved output without running commands.
- `Back`: move selection one tick earlier.
- `Forward`: move selection one tick later.
- `Branch From Tick`: create a new child branch from the selected tick.
- `Run Tick`: rerun the selected command and replace that tick's saved output, error text, exit code, timestamp, and duration.
- `Run To Tick`: rerun tick 1 through the selected tick and replace those saved results in place.
- `Delete Tick`: remove the selected tick and renumber later ticks.
- `Delete` key: same as `Delete Tick`.

Important behavior:

- `Run Tick` does not create a new branch.
- `Run Tick` does not append a new tick.
- `Run To Tick` does not create a new branch.
- `Replay Logs` never touches files and never runs commands.
- Use `Branch From Tick` when you want to preserve the existing timeline and experiment separately.

## 6. Code / Recipe Editor

The Code / Recipe Editor is the bottom-middle panel.

It can hold command recipes or regular text files such as `.psc`, `.cmd`, `.bat`, `.ps1`, and `.txt`.

For recipes:

- each non-empty line is treated as one command
- lines beginning with `#` are ignored

Controls:

- `Open File`: open a script or command text file into the editor.
- `Save File`: save the editor contents.
- `Load Branch`: copy the selected timeline's commands into the editor.
- `Run Recipe`: start a fresh `recipe-run-...` session and run the editor commands from tick 1.
- `Save Profile`: save the editor commands as a named profile.
- `Save Branch Profile`: save the loaded branch commands as a named profile.

`Run Recipe` is meant for complete workflows. It does not append to the currently selected timeline.

## 7. Profiles

Profiles are saved recipes. They are shown in the top-right panel.

Use profiles for repeatable workflows such as:

- compile selected scripts
- clean build output
- compile all scripts
- list generated files
- package a release

Controls:

- single-click: load profile commands into the Recipe Editor
- double-click: run the selected profile as a fresh profile session
- `Run`: run the selected profile as a fresh profile session
- `Delete`: remove the selected profile

Profile runs create new `profile-...` sessions. They do not append to the currently selected branch.

## 8. Output / Live Shell

The Output / Live Shell is the bottom-right panel.

The output pane shows:

- saved tick output when you select a tick
- replayed logs when you use `Replay Logs` or `Replay`
- live stdout/stderr while commands are running
- WarpShell status messages

Controls:

- `Clear`: clear the output pane.
- `Replay`: replay saved logs for the selected timeline.
- command input: type a command and press `Enter` to run it live.
- `Up`: previous command from shell history.
- `Down`: next command from shell history.

Special Live Shell commands:

```cmd
clear
cls
```

These clear the output pane.

## 9. Timeline Fork Prompt

If you select an earlier tick and later ticks already exist, then type a new Live Shell command, WarpShell asks what to do.

Choices:

- `Branch`: create a child branch from the selected tick, then run the new command there.
- `Overwrite`: remove later ticks from the current timeline, then run the new command as the next tick.
- `Cancel`: leave the timeline unchanged and keep the command in the input box.

Example:

1. Select tick 4 in a timeline that already has ticks 5 and 6.
2. Type `echo testing from tick 4`.
3. Press `Enter`.
4. Choose `Branch` to preserve ticks 5 and 6, or choose `Overwrite` to replace the future timeline.

This prompt is there to prevent accidental appends when you meant to continue from an earlier tick.

## 10. Included Fake Project

The fake mod is here:

```text
examples/FakeSkyrimMod
```

Source files:

```text
scripts/Source/WSA_QuestController.psc
scripts/Source/WSA_Utility.psc
scripts/Source/WSA_BrokenExample.psc
```

Output folder:

```text
build/Scripts
```

The fake compiler is here:

```text
tools/fake_papyrus_compiler.py
```

It is not Bethesda's compiler. It is a safe demo tool.

It succeeds on normal `.psc` files, prints warnings for `; WARN:`, fails for `; ERROR:`, and writes fake `.pex` text files.

Useful fake compiler options:

- `--recursive`: compile `.psc` files in subfolders.
- `--clean`: delete the output folder before compiling.
- `--strict`: print stricter demo output.
- `--fail-on-warning`: treat warnings as a failed build.

## 11. Included Sample Branches

The package ships with clean sample history.

`sample-papyrus-project`

Base timeline:

1. `cd "%WARPSHELL_PACKAGE%examples\FakeSkyrimMod"`
2. `dir scripts\Source`
3. clean fake compile for `WSA_QuestController.psc` and `WSA_Utility.psc`
4. `dir build\Scripts`

`warning_review @ tick 2`

Branch from the base session at tick 2. It compiles `WSA_Utility.psc`, which contains an intentional warning.

`broken_script_test @ tick 3`

Nested branch from `warning_review` at tick 3. It compiles `WSA_BrokenExample.psc`, which contains an intentional error.

## 12. Included Sample Profiles

`01_fake_compile_clean`

Changes into the fake mod folder and compiles two sample scripts. One warning is expected, but the profile succeeds.

`02_fake_compile_with_error`

Runs the fake compiler on the intentionally broken script. This is useful for testing `Halt on error`.

`03_clean_then_compile_all`

Deletes fake build output, then recursively compiles all `.psc` files under the sample source folder.

`04_show_fake_build_outputs`

Lists generated fake `.pex` files.

## 13. Recommended First Test

1. Launch WarpShell.
2. Click `sample-papyrus-project` in Branch History.
3. Click each tick in the timeline.
4. Click tick 2, then click `Rewind`.
5. Click `warning_review @ tick 2` in Branch History.
6. Click `broken_script_test @ tick 3`.
7. Notice the nested branch structure.
8. Click `Replay Logs` to replay saved output without running anything.
9. Click profile `01_fake_compile_clean`.
10. Click `Run` in the Profiles panel.
11. Watch a new profile session appear in Branch History.

## 14. Live Shell Test

Select or create a session, then run these commands in the Live Shell input:

```cmd
cd "%WARPSHELL_PACKAGE%examples\FakeSkyrimMod"
dir scripts\Source
python "%WARPSHELL_PACKAGE%tools\fake_papyrus_compiler.py" scripts\Source\WSA_QuestController.psc -i scripts\Source -o build\Scripts --strict
dir build\Scripts
```

Expected behavior:

- each command appears in live output
- each command becomes a tick
- the current working directory updates after `cd`
- generated fake `.pex` files appear in `build\Scripts`

## 15. Recipe Test

1. Select `sample-papyrus-project`.
2. Click `Load Branch`.
3. The Recipe Editor fills with that timeline's commands.
4. Click `Run Recipe`.
5. WarpShell creates a new `recipe-run-...` session.
6. The run starts at tick 1.

Recipes are complete workflows, not timeline appends.

## 16. Branch Test

1. Select `sample-papyrus-project`.
2. Select tick 2.
3. Click `Branch From Tick`.
4. Name it `my_test_branch`.
5. A new branch appears under the current session.
6. Select that branch.
7. Use Live Shell to run:

```cmd
echo testing branch
```

The branch gets a new tick without changing the original session.

## 17. Run Tick And Run To Tick

Run Tick:

1. Select a session with several ticks.
2. Select one tick.
3. Click `Run Tick`.
4. WarpShell reruns only that command and updates that tick in place.

Run To Tick:

1. Select a session with several ticks.
2. Select tick 3, for example.
3. Click `Run To Tick`.
4. WarpShell reruns tick 1, tick 2, and tick 3, replacing those saved results in place.

Neither control creates a new branch. Use `Branch From Tick` when you want a separate experiment.

## 18. Delete Tick

1. Select a tick.
2. Click `Delete Tick`.
3. Confirm.

The tick is removed and later ticks are renumbered. This does not re-execute commands. It only edits saved history.

## 19. Delete Branch Or Session

1. Select a branch or session in Branch History.
2. Click `Delete`.
3. Confirm.

The JSON file is moved to:

```text
sample_warp_home/deleted
```

## 20. Creating A Real Papyrus Profile Later

When connecting WarpShell to a real Skyrim setup, profile commands will look more like:

```cmd
cd "C:\Path\To\Your\Mod"
"C:\Path\To\PapyrusCompiler.exe" "scripts\Source\MyScript.psc" -i="scripts\Source;C:\Path\To\Skyrim\Data\Scripts\Source" -o="Data\Scripts"
```

Exact Papyrus compiler arguments vary by Creation Kit, game install, and mod setup.

Use the fake compiler first so you understand WarpShell's workflow before wiring in real paths.

## 21. Saved Data Files

Profiles:

```text
sample_warp_home/profiles.json
```

Sessions:

```text
sample_warp_home/sessions/*.warp.json
```

Deleted sessions:

```text
sample_warp_home/deleted
```

Each tick records:

- tick number
- timestamp
- cwd
- filtered environment
- command
- stdout
- stderr
- exit code
- duration

## 22. Resetting The Demo

Run:

```text
Reset Sample Data.bat
```

This restores sample profiles and sessions from:

```text
sample_warp_home_seed
```

Use this when the demo data gets messy during testing.

## 23. Optional Command-Line Scripts

The GUI is the intended V2 Alpha workflow, but the older scripts are still included.

List sessions:

```cmd
python warpshell\replay.py list
```

Show saved logs:

```cmd
python warpshell\replay.py replay sample-papyrus-project
```

Re-execute a session live:

```cmd
python warpshell\replay.py replay sample-papyrus-project --execute
```

Start the typed recorder:

```cmd
python warpshell\warpshell.py
```

Most users should use `Launch WarpShell V2 Alpha.bat`.

## 24. Known Alpha Limitations

- WarpShell is not a full terminal emulator.
- Interactive console apps may not behave like they do in native CMD or PowerShell.
- `cd` persists inside WarpShell, but arbitrary shell state changes may not.
- Profiles are plain command lists.
- There is no built-in Papyrus compiler path discovery yet.
- There is no packaged `.exe` yet.
- The fake compiler is only for testing the UI and workflow.

## 25. Best Practices

Use `Replay Logs` before running live commands if you only need to inspect history.

Use Live Shell for exploration.

Use `Branch From Tick` or the fork prompt's `Branch` choice for experiments you want to preserve.

Use `Overwrite` only when you intentionally want to replace future ticks.

Use `Save Profile` once a command sequence works.

Use `Run Recipe` when you want to run a complete workflow from the start.

Use `Delete Tick` only for cleaning messy history.

Use `Reset Sample Data.bat` when teaching or testing from a clean slate.

## 26. Troubleshooting

If WarpShell does not start:

1. Install Python 3.11 or newer.
2. Run `Launch WarpShell V2 Alpha.bat`.
3. If the window closes immediately, open Command Prompt in the package folder and run:

```cmd
python warpshell\warp_gui.py
```

If profiles or sample branches are missing:

1. Close WarpShell.
2. Run `Reset Sample Data.bat`.
3. Launch again.

If a command cannot find files:

1. Check the cwd line above the Live Shell input.
2. Run:

```cmd
echo %WARPSHELL_PACKAGE%
dir "%WARPSHELL_PACKAGE%examples\FakeSkyrimMod"
```

If a fake compile fails:

Open the source file and look for:

```text
; ERROR:
```

That marker intentionally causes a compiler failure.
