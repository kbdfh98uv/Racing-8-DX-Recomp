#include <cstdint>
#include <cstdio>
#include <dlfcn.h>

#include <emscripten.h>

namespace {

enum BrowserFeature : std::uint32_t {
    WebAssemblyFeature = 1u << 0,
    WebGpuFeature = 1u << 1,
    GamepadFeature = 1u << 2,
    SharedMemoryFeature = 1u << 3,
    SecureContextFeature = 1u << 4,
};

void* g_side_module_handle = nullptr;

EM_JS(std::uint32_t, detect_browser_features, (), {
    let features = 0;

    if (typeof WebAssembly === "object") {
        features |= 1;
    }
    if (typeof navigator !== "undefined" && navigator.gpu) {
        features |= 2;
    }
    if (typeof navigator !== "undefined" &&
        typeof navigator.getGamepads === "function") {
        features |= 4;
    }
    if (typeof SharedArrayBuffer === "function" &&
        typeof crossOriginIsolated !== "undefined" &&
        crossOriginIsolated) {
        features |= 8;
    }
    if (typeof isSecureContext !== "undefined" && isSecureContext) {
        features |= 16;
    }

    return features;
});

EM_JS(void, report_browser_features, (std::uint32_t features), {
    const status = document.getElementById("runtime-status");
    if (!status) {
        return;
    }

    const check = (bit) => (features & bit) !== 0;
    const lines = [
        "WebAssembly: " + (check(1) ? "available" : "unavailable"),
        "WebGPU: " + (check(2) ? "available" : "unavailable"),
        "Gamepad API: " + (check(4) ? "available" : "unavailable"),
        "Shared memory: " + (check(8) ? "available (cross-origin isolated)" : "not enabled"),
        "Secure context: " + (check(16) ? "yes" : "no")
    ];
    status.textContent = lines.join("\\n");

    const gpuStatus = document.getElementById("gpu-status");
    if (!navigator.gpu) {
        gpuStatus.textContent = "WebGPU is unavailable in this browser or origin.";
        return;
    }

    gpuStatus.textContent = "Requesting a WebGPU adapter...";
    (async () => {
        let device = null;
        try {
            const adapter = await navigator.gpu.requestAdapter();
            if (!adapter) {
                throw new Error("No compatible WebGPU adapter was found.");
            }

            device = await adapter.requestDevice();
            gpuStatus.textContent =
                "WebGPU device initialized successfully. Renderer integration is not implemented yet.";
        } catch (error) {
            gpuStatus.textContent = "WebGPU initialization failed: " +
                (error && error.message ? error.message : String(error));
        } finally {
            if (device) {
                device.destroy();
            }
        }
    })();
});

EM_JS(void, report_module_status, (const char* message), {
    const node = document.getElementById("module-status");
    if (node) {
        node.textContent = UTF8ToString(message);
    }
});

EM_JS(void, report_module_result, (int input, int output, int passed), {
    const node = document.getElementById("module-status");
    if (node) {
        node.textContent = passed
            ? "PASS: loaded a separate WebAssembly side module, resolved its exported ABI function, and executed " +
              input + " -> " + output + "."
            : "FAIL: side-module ABI returned " + output + " for input " + input + ".";
    }
});

void on_side_module_loaded(void*, void* handle) {
    g_side_module_handle = handle;
    if (!g_side_module_handle) {
        report_module_status("FAIL: asynchronous side-module callback returned an empty handle.");
        return;
    }

    using TransformFunction = int (*)(int);
    dlerror();
    auto transform = reinterpret_cast<TransformFunction>(
        dlsym(g_side_module_handle, "mk8dx_web_fixture_transform"));
    const char* error = dlerror();

    if (error || !transform) {
        report_module_status(error ? error : "FAIL: exported side-module symbol was not found.");
        return;
    }

    constexpr int input = 21;
    const int output = transform(input);
    report_module_result(input, output, output == 43);
}

void on_side_module_error(void*) {
    const char* error = dlerror();
    report_module_status(error ? error : "FAIL: Emscripten could not load the WebAssembly side module.");
}

void start_side_module_test() {
    report_module_status("Loading separate WebAssembly side module asynchronously...");
    emscripten_dlopen(
        "/mk8dx_web_side_module.wasm",
        RTLD_NOW,
        nullptr,
        on_side_module_loaded,
        on_side_module_error);
}

} // namespace

extern "C" {

EMSCRIPTEN_KEEPALIVE
int mk8dx_web_abi_version() {
    return 1;
}

EMSCRIPTEN_KEEPALIVE
std::uint32_t mk8dx_web_features() {
    return detect_browser_features();
}

} // extern "C"

int main() {
    report_browser_features(detect_browser_features());
    start_side_module_test();
    return 0;
}
