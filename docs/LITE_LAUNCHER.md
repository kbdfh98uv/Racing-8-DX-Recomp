# mk8dx-lite basic launcher

A separate first-party Qt Widgets executable, not a skin or WebView. It uses only ordinary widgets, the existing shared package validation and the setup CLI. It starts the validated installed engine and exits; no GUI process remains resident in the race.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --target mk8dx-lite
./build/app/mk8dx-lite
```

For a packaged Linux AppImage built with this revision, pass `lite` to AppRun (or the AppImage itself). The legacy launcher remains the default for backward compatibility until the new UI is certified. Windows source target is also provided; full Windows packaging and gameplay require validation.

- Prepare from locally supplied ExeFS/RomFS or base/update/keys/firmware; the existing setup helper performs the same checks and build, and keeps originals. The portable build option selects x86-64 generated code, not a new engine CPU minimum.
- Verify runs the existing test boot. Play checks the installed package, rejects conflicting root/content environment settings, passes existing settings and optional fullscreen to the strict engine, then exits on successful process creation. Process creation is not proof of a successful boot. Output goes to the local configuration directory's lite-launch.log.
- This basic UI does not handle mod conversion/merging, account/network services, DLC import or advanced graphics editing; retain the legacy launcher for these workflows. It reads existing settings rather than silently replacing them. Configure graphics in the game's existing menu.
- No game data, generated code, keys or firmware are shipped. No JIT/interpreter fallback is added.

The CTest smoke test runs the actual UI with isolated XDG roots and offscreen Qt. Full preparation, Windows and Linux engine launch remain hardware/integration tests.
