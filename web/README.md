# mk8dx-lite browser port

This directory is an isolated browser target. It does not change the desktop launcher, native engine, native renderer, or their build system.

## Current milestone: browser bootstrap

The first milestone is deliberately small and testable:

- Build a standalone WebAssembly module with Emscripten.
- Load it from a normal browser page.
- Detect WebAssembly, WebGPU, Gamepad API, secure-context and cross-origin-isolation support.
- Request and release a WebGPU device to prove that the browser can initialize the API.
- Keep game files out of the repository and out of the generated web artifacts.

The page is **not a game build** and does not pretend to render gameplay. It is the browser host foundation that later engine work can attach to.

### Validation

The GitHub Actions browser build completed successfully in [run 48399641947](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48399641947). Emscripten configured the target, compiled the WASM module, verified the HTML/JS/WASM artifacts and uploaded the `mk8dx-lite-webassembly-bootstrap` artifact.

This validates compilation and artifact production only. It does **not** yet prove execution in Chrome, WebGPU rendering, AOT game-module loading or gameplay.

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
- The current experimental memory/runtime path includes native host assumptions; the Vulkan backend loads `libvulkan.so.1` and uses Vulkan handles.
- The independent AOT translator and runtime are still experimental. The repository roadmap records incomplete control-flow and instruction coverage, runtime integration, graphics and real-title acceptance.

A browser port therefore needs a **separate WebAssembly bundle format and browser runtime**, not just an Emscripten flag added to the desktop build.

## Planned work

1. **W0 — Browser bootstrap (implemented; CI build passes):** Emscripten build, page loader and capability probes.
2. **W1 — WebAssembly AOT output:** teach the experimental builder to emit a browser-compatible module set or one statically linked module, with an explicit coverage manifest. Preserve strict fail-closed behavior; no interpreter/JIT fallback.
3. **W2 — Browser runtime:** replace native shared-library loading, host pointer assumptions, fault handlers and platform-specific memory operations with WebAssembly linear-memory and explicit guest-memory checks. Establish module ABI, imports, relocation and cross-module call rules.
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

A complete Chrome port is not achieved yet. W0 only establishes a clean, independently buildable browser target and a reproducible place to develop the real port. W1–W5 remain future work.
