# mk8dx-lite browser port

This directory is an isolated browser target. It does not change the desktop launcher, native engine, native renderer, or their build system.

## Current milestone: browser host and module-loading proof

The browser target now has two independent pieces:

- A main Emscripten/WebAssembly module that loads in a browser, reports platform capabilities and requests a WebGPU device.
- A tiny separately linked WebAssembly side-module fixture. The main module asynchronously loads it through `emscripten_dlopen()`, resolves an exported C ABI symbol with `dlsym()`, and checks a deterministic function result.

The fixture validates a browser-compatible **module loading pattern** that may support the future per-module AOT output. It is not a translated game module and does not implement the MK8D guest ABI, relocations, cross-module guest calls or game runtime. The page is **not a game build** and does not pretend to render gameplay.

Emscripten's documented dynamic-linking model uses one main module plus multiple side modules. Runtime-loaded side modules need to be accessible through the virtual filesystem, and asynchronous `emscripten_dlopen()` is available so larger modules do not need to be synchronously compiled on Chromium's main thread. Pthreads plus dynamic linking are still documented as experimental. See the [Emscripten dynamic linking documentation](https://emscripten.org/docs/compiling/Dynamic-Linking.html) and [emscripten.h API reference](https://emscripten.org/docs/api_reference/emscripten.h.html#compiling).

## Validation

The initial browser bootstrap completed in [CI run 48399641947](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48399641947). It configured Emscripten, compiled the main module, verified its artifacts and uploaded the bootstrap.

The side-module loader proof passed in [headless Chrome CI run 48401149124](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48401149124): the page loaded, Emscripten asynchronously loaded the separate `.wasm` side module, `dlsym()` resolved its exported C ABI function, and the test observed the expected result (21 → 43). This validates the fixture's browser loading path, not the future game-module ABI or any game execution. WebGPU initialization is requested by the page, but the CI acceptance condition is the side-module test rather than a certified GPU-rendering test.

## Build

Install the Emscripten SDK and CMake 3.22+, then run from the repository root:

```sh
emcmake cmake -S web -B build/web -DCMAKE_BUILD_TYPE=Release
cmake --build build/web --parallel
```

The result is written to `build/web/dist/`. Serve that directory over HTTPS or localhost; browsers generally restrict WebGPU and powerful web features on insecure origins.

Do not open the generated page using a `file://` URL. A local static server is sufficient for this bootstrap.

## Porting constraints discovered in the existing code

The current native experimental bundle is not directly browser-loadable:

- `recompiler/build_bundle.py` explicitly requires an x86-64 Linux or MinGW compiler and emits `.so` / `.dll` modules.
- `recompiler/run_bundle.py` loads those host libraries through Python `ctypes`.
- `recompiler/aot_context.h` contains x86-specific SIMD intrinsics and inline assembly. Some vector paths have scalar alternatives, but floating-point helpers and other features need a deliberate WebAssembly implementation and semantic tests.
- The current experimental memory/runtime path includes native host assumptions; the Vulkan backend loads `libvulkan.so.1` and uses Vulkan handles.
- The independent AOT translator and runtime are still experimental. The repository roadmap records incomplete control-flow and instruction coverage, runtime integration, graphics and real-title acceptance.

A browser port therefore needs a **separate WebAssembly bundle format and browser runtime**, not just an Emscripten flag added to the desktop build.

## Planned work

1. **W0 — Browser host (implemented; initial CI build passes):** Emscripten build, page loader, capability probes and WebGPU device initialization request.
2. **W1 — Separate AOT modules (loader fixture added; game integration pending):** replace the fixture with real AOT modules, define a stable Wasm guest-module ABI, validate symbols/imports/relocations, and add a coverage manifest. The current native bundle builder still targets x86-64; do not relabel its existing `.so` files as browser modules. Preserve strict fail-closed behavior; no interpreter/JIT fallback.
3. **W2 — Browser runtime:** replace native shared-library loading, host pointer assumptions, fault handlers and platform-specific memory operations with WebAssembly linear-memory and explicit guest-memory checks. Establish module ABI, imports, relocation and cross-module call rules. Browser threads and dynamic linking must be designed together rather than assumed to work unchanged.
4. **W3 — WebGPU renderer:** implement an NVN-to-WebGPU backend. The desktop Vulkan backend is not reusable as-is. WebGPU consumes WGSL, so the existing SPIR-V-producing shader path needs a validated WGSL route (direct emission or a separately audited conversion step).
5. **W4 — Platform services:** browser-safe files/save storage, audio, gamepad input, scheduling/workers and synchronization. Use cross-origin isolation only when shared memory is actually required.
6. **W5 — Game acceptance:** privately supplied game files, title boot, menus, audio, controller input, and a complete single-player race in Chrome. Publish no game data, keys, firmware or generated title modules.

## Non-goals

- No remote game streaming or server-side rendering.
- No emulator embedded in the browser.
- No bundled copyrighted game content, keys or firmware.
- No fake gameplay/demo presented as a successful port.
- No weakening of AOT coverage or runtime guards to make a build appear to work.

## Current truth

A complete Chrome port is not achieved yet. The current work is a browser host plus a proof that Emscripten can asynchronously load a separate WebAssembly side module. Real MK8D AOT modules, guest runtime, game services, NVN-to-WebGPU rendering and full single-player acceptance remain future work.
