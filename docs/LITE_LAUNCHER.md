# mk8dx-lite — full-feature launcher

`mk8dx-lite` is the project's modern Qt Widgets launcher frontend. It shares the already validated application logic with the original `kartrecomp` launcher, while presenting it through a redesigned dark interface with a vertical navigation rail.

The two executables intentionally have the same capabilities:

- **Setup:** locate and prepare user-supplied game files, run the existing validation/build pipeline, verify modules and follow build progress.
- **Play:** select window mode, resolution, aspect ratio, language, audio and other launch settings; start and stop the game; inspect logs and update the launcher.
- **Storage:** inspect, move and import supported game data safely.
- **Graphics:** configure renderer options and the settings shared with the in-game menu, including scaling, frame generation, HDR, quality and performance presets.
- **Controllers:** configure controller mapping.
- **Mods:** import, enable, disable and remove data mods, with the existing CTGP DX conversion and compatibility handling.
- **Miis:** create and manage Mii data.
- **Online play:** use the existing multiplayer and account pages.

These are the same underlying pages, validators, storage operations, mod conversion tools, updater, settings files and engine launch path used by `kartrecomp`. The modern frontend changes presentation and navigation, not the game's build or runtime behavior. Both keep the existing settings identity and command-line options for compatibility.

## Build

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --target mk8dx-lite
./build/app/mk8dx-lite
```

Build the original interface separately with:

```sh
cmake --build build --target kartrecomp
```

The modern frontend uses the same translations and follows the same `--nolauncher`, `--play`, and fullscreen command-line paths. The release AppImage already contains both executables; run the modern frontend with `AppRun lite`. The default entry point remains the original launcher until the modern build passes its UI and integration checks.

The launcher is not itself a proof that the independent recompiler or a specific game build is playable. The existing strict module validation and engine acceptance gates remain in force. No game data, keys, firmware or generated game code are distributed.
