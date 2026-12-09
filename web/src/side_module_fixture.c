#include <emscripten.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * This fixture proves that the browser runtime can asynchronously load a
 * second, separately linked WebAssembly module and resolve an exported ABI
 * symbol from it. It is not game code.
 */
EMSCRIPTEN_KEEPALIVE
int mk8dx_web_fixture_transform(int value) {
    return value * 2 + 1;
}

#ifdef __cplusplus
}
#endif
