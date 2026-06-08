FakeSkyrimMod is a tiny demo project for WarpShell V2 Alpha.

It is not a real Skyrim mod. It gives users safe files and commands to test:

- successful fake Papyrus compiles
- warning output
- intentional compiler failure
- recipe runs
- timeline ticks
- branches
- profiles

The fake compiler writes .pex-looking text files into build/Scripts.

Suggested WarpShell tests:

- replay the included sample timelines without running commands
- run profile 01_fake_compile_clean for a successful compile
- run profile 02_fake_compile_with_error to test halt-on-error
- branch from an earlier tick and try a different fake compiler command
- use Reset Sample Data.bat from the package root to restore clean samples
