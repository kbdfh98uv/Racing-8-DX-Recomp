# Recompiler backend evaluation: SwitchRECOMP

**Evaluated:** 2026-12-05  
**Target branch:** `low-spec-optimization`  
**Candidate:** [SwitchRECOMP-Dev/SwitchRECOMP](https://github.com/SwitchRECOMP-Dev/SwitchRECOMP), inspected at commit [`713c8618689afb26b904673a0f2f9901eb6baf7b`](https://github.com/SwitchRECOMP-Dev/SwitchRECOMP/commit/713c8618689afb26b904673a0f2f9901eb6baf7b).

## Decision

**Do not replace the current game pipeline with SwitchRECOMP as-is, and do not vendor its runtime.** Keep it as a technical reference while the project develops a first-party, strict-static translation toolchain.

This is not a judgement that SwitchRECOMP is a bad project. It has useful work in AArch64 instruction templates, control-flow discovery, and parallel C generation. The problem is architectural fit: its full execution path includes runtime interpretation/dispatch fallbacks and a Horizon/Maxwell emulation runtime. Racing 8 DX Recomp's target is stricter: translated game instructions must be accounted for ahead of time, and the game must run on the project's own kernel/services and direct NVN-to-Vulkan renderer, not an emulated Maxwell GPU.

No SwitchRECOMP source code has been copied into this repository. The incomplete local translator scaffold created during the initial evaluation was removed rather than left as dead code.

## What was inspected

The upstream repository's default branch was at one commit during this evaluation. GitHub reported its latest pushed commit as 2026-11-08; release v190 was published on 2026-11-08. The repository page described it as an AArch64-to-C static recompiler with OpenGL and optional Vulkan. That date alone does not prove it is faster or more complete than the pinned exporter used here.

The inspection covered:

- `README.md`: project layout and stated execution model.
- `a64.py`: 52 declarative instruction-pattern templates, shared static/dynamic generation context, scalar integer/FP handling, and an AdvSIMD fast subset.
- `codegen.py`: function discovery, control-flow recovery, per-function C output, and generated interpreter support.
- `switchrecomp.py`: runtime build and module generation flow.
- `DEVELOPER_GUIDE.md`, `CHANGELOG_v190.txt`, and `REGRESSION.md`: runtime architecture, recent changes, and stated game/GPU validation.
- `NOTICE.txt` and `LICENSE.txt`: AGPL-3.0 and additional attribution conditions.

## Technical comparison

| Area | SwitchRECOMP | Racing 8 DX Recomp target |
|---|---|---|
| Translation output | AArch64 to C, then host compiler | AOT native host code; C/IR output is acceptable if fully resolved before launch |
| Control flow | Static functions and direct branches where recovered; unresolved targets use `CALLDYN` | Resolve/import/relocation/branch edges during the build; unresolved guest control flow is a build error |
| Unsupported instructions | Shared templates also generate a dynamic interpreter; uncommon AdvSIMD operations can call `swr_simd` | No guest instruction interpreter or runtime decoding fallback |
| Runtime OS | C runtime for Horizon kernel, IPC and services | First-party `runtime/kart_runtime/` and narrow platform adapters |
| Graphics | Maxwell GPU command processing, OpenGL and optional Vulkan path | Native translation of the game's NVN calls to Vulkan; no Maxwell GPU emulation |
| Vulkan status | v190 changelog marks its Vulkan renderer as a test and Windows-only; it uses ScarletNX's GPU front end | Linux and Windows are targets; the Vulkan path is already part of the project's native-renderer direction |
| N100 evidence | No matched N100 benchmark against this project was found in the inspected release/test material | Must be measured on the actual Intel N100 with repeatable CPU/GPU/frame-time/RAM tests |

### Important implementation details

1. `a64.py` explicitly describes its instruction templates as serving both static translation and dynamic interpretation. The static mode is useful, but `codegen.py` also emits interpreter support and dynamic dispatch for unresolved control flow. This is not a strict-static-only pipeline.
2. Less common AdvSIMD operations use the runtime helper `swr_simd`; the source emits a runtime call carrying the guest instruction word. That is an understandable compatibility strategy for a general-purpose recompiler, but it is not acceptable as a hidden fallback in this project's strict-static engine.
3. The SwitchRECOMP README describes a C runtime that emulates Horizon OS and the Maxwell GPU. Its v190 changelog describes the optional Vulkan backend as Windows-only and says its GPU engines/macro interpreter/ASTC decoder are ported from Eden and yuzu. This is not the native NVN-to-Vulkan route already pursued here.
4. Its control-flow analysis and C chunking are worth studying conceptually. However, generated code depends on its `CPU` structure, runtime callback ABI, loader, and service/GPU conventions. Dropping the Python translator into the current engine would not be a safe backend swap; it would require an ABI and runtime rewrite plus full game-specific coverage proof.

## Licensing and provenance

SwitchRECOMP is licensed under AGPL-3.0 and its `NOTICE.txt` adds terms requiring:
- the SwitchRECOMP startup screen and its logo/copyright text to remain visible at startup of the recompiler and every game built from a derivative;
- the NOTICE/copyright notice to be retained;
- visible credit to “SwitchRecomp by MZ Labs”.

The optional Vulkan renderer has its own GPL-3.0 notice. The additional startup-screen requirement is a material product requirement, not a harmless file-header attribution. It would need to be accepted deliberately before any source reuse. This project currently identifies itself as GPL-3.0-or-later; combining code must be reviewed for the exact obligations rather than assumed to be a drop-in library integration.

## What we can learn without copying code

- Discover functions from symbols, unwind metadata and relocation/control-flow evidence, then validate the recovered graph.
- Separate instruction decoding, semantic lowering, control-flow recovery and code emission instead of mixing them in one exporter.
- Generate code in bounded chunks and compile independent pieces in parallel, while preserving deterministic output.
- Maintain a machine-readable instruction-coverage report, with each unsupported instruction tied to a guest PC and an explicit build failure.
- Use independent test fixtures for guest integer, FP, memory, flags, SIMD and branch semantics.

These are engineering ideas, not permission to import an interpreter fallback or Maxwell runtime.

## Replacement gates

A first-party backend must not replace the existing exporter until all of these gates pass:

1. **Input coverage:** every executable AArch64 instruction in both supported MK8D module sets (3.0.4 and 4.0.1) is classified. The report is reproducible and names every address.
2. **Strict translation:** every guest instruction in the covered executable ranges is decoded and lowered at build time; unsupported instructions stop the build with actionable diagnostics. Direct branches, imports and relocations are validated before launch. Computed/indirect branches may perform a bounded lookup only among already compiled native AOT blocks/functions; an unknown target must fail explicitly, never enter an interpreter or JIT. A native SIMD helper is acceptable only when the operation is identified at build time and the helper executes its native semantics without decoding a guest instruction at runtime. SwitchRECOMP's `CALLDYN` path is unacceptable specifically because a lookup miss falls back to `swr_interp_entry`.
3. **ABI and loader:** module ordering, cross-module calls, relocation types, function pointers, jump tables, TLS, stack/unwind behavior and imports are tested explicitly.
4. **Semantic correctness:** golden and differential tests cover integer widths/flags, FP corner cases, loads/stores, atomics, SIMD and control flow. Host C/C++ undefined behavior must not alter guest semantics.
5. **Runtime separation:** generated modules run through `kart_runtime` without fetching or linking an emulator runtime. The renderer remains native NVN-to-Vulkan.
6. **Game acceptance:** boot, menus, audio, controller input, saves, 1P/2P/4P races and long sessions pass on real game data.
7. **Low-spec performance:** measure translation time, compiler peak memory, output size, CPU frame time, 1% lows, GPU time, RAM and swap on the N100. No claimed speedup without matched runs.

Until those gates pass, the existing exporter is a **legacy reference path**, not proof that the final independent toolchain is finished. The first-party runtime in `runtime/kart_runtime/` remains the destination architecture; this evaluation does not change that ownership boundary.


## Current branch buildability

The full engine is not yet a validated clean-checkout build on this branch. `docs/ENGINE_OWNERSHIP.md` records that the pinned integration tree is missing the authored strict-static loader source expected by `packaging/windows/fetch-fork.sh`; the fetch script deliberately stops instead of generating a stub. The low-spec package metadata also labels the engine as `blocked_missing_authored_static_loader`.

The repository does have an end-to-end static-coverage acceptance check: `tests/acceptance-linux.sh` launches the locally built game and requires `recomp_coverage.txt` to contain `fully static`. The smaller `tests/test_module_guard.sh` checks engine/module presence, ABI and engine-version mismatches; it is not a substitute for the real-game coverage check.

This matters for backend comparisons: there is no valid performance comparison until the same MK8D build can be exported, linked and booted through a reproducible engine build. Do not infer performance from synthetic codegen tests or from another project's game results.

## Revisión adicional de SwitchRECOMP v190 (2026-12-05)

Esta sección incorpora el changelog v190 compartido durante la revisión. Precisa el análisis del renderer: no es correcto describir toda la release como si solo tuviera OpenGL. v190 también incluye un renderer Vulkan experimental, con un alcance y una procedencia concretos.

### Renderer Vulkan de v190

Según el changelog v190:

- El renderer Vulkan está marcado como experimental/de prueba y es solo para Windows.
- Requiere Vulkan 1.3.
- Usa el front-end de GPU y renderer de ScarletNX, con generación de shaders SPIR-V.
- Los GPU engines, el macro interpreter y el decodificador ASTC se portaron desde Eden/yuzu.
- Tiene limitaciones frente al renderer principal: varias herramientas de captura/tracing y funciones de presentación no están disponibles o tienen restricciones en esta ruta.

Esto hace que Vulkan v190 merezca una evaluación técnica separada, pero no lo convierte en una implementación NVN-to-Vulkan independiente. La ruta descrita sigue procesando el modelo de GPU emulada y reutiliza componentes de la familia Eden/yuzu. Tampoco demuestra soporte Linux ni rendimiento en Intel N100.

La descripción de la tabla anterior debe leerse con este matiz: SwitchRECOMP ofrece OpenGL como ruta general y una ruta Vulkan experimental Windows-only en v190; ninguna de las dos satisface por sí sola el objetivo de renderer nativo de este proyecto.

### Ideas de ingeniería que sí merecen investigación

El changelog también registra cambios que pueden inspirar trabajo original, siempre con mediciones y diseño propios:

- Aislar la compilación de shaders en un proceso auxiliar para reducir el impacto de drivers problemáticos.
- Watchdog para detectar bloqueos del trabajo GPU.
- Trazas de GPU y buffers circulares de eventos para diagnóstico.
- Ordenar/indizar bloques de memoria para acelerar búsquedas.
- Tabla de consulta de 64K entradas para decodificación de shaders.
- Validación de viewport y sanitización de parámetros.
- Mejoras en flush asíncrono de render targets y soporte de mipmaps por compute.
- Ajustes de stack y límites de workers para evitar sobrecarga o fallos en equipos con recursos limitados.

No se deben copiar implementaciones ni asumir que estas técnicas se transfieren directamente. Por ejemplo, una tabla de decodificación de shaders de una GPU emulada no equivale a acelerar la traducción AArch64 del juego. Cada propuesta necesita una hipótesis, un benchmark y pruebas de equivalencia en la arquitectura de Racing 8 DX Recomp.

### Criterio actualizado

La decisión no cambia: no adoptar SwitchRECOMP como backend completo ni importar su runtime/renderizador. Mantenerlo como referencia técnica, comparar ideas individualmente y exigir compatibilidad con la traducción estática estricta, runtime propio y renderer NVN-to-Vulkan.

## Registro de validación CI — 2026-12-05

Workflow: [Linux low-spec engine, run 47488317038](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47488317038).

Resultado observado: falló en el paso “Apply pinned patches”. La clonación del commit fijado y la aplicación de los parches 0001 a 0019 terminaron correctamente. El script se detuvo al comprobar que no existen estos dos archivos en el árbol preparado:

- src/frontend_common/kart_static_recomp.cpp
- src/frontend_common/kart_static_recomp.h

Los pasos de configuración CMake, compilación, guard de módulos y staging de artefactos fueron omitidos. Por lo tanto, este run no valida compilación ni cobertura estática del motor. La parada es intencional: el fetch script exige la implementación authored real y prohíbe reemplazarla por stubs.

Próxima acción técnica: localizar el origen histórico y la interfaz esperada de esos dos archivos (historial del repositorio, patches y referencias de build), determinar si existe una implementación recuperable y auditable, y documentar su procedencia antes de restaurar o reescribirla. No cambiar el pin, no desactivar el guard y no generar una implementación ficticia para desbloquear CI.

Detailed file-by-file findings from the supplied archive are recorded in [SWITCHRECOMP_SOURCE_AUDIT.md](SWITCHRECOMP_SOURCE_AUDIT.md).

## Preferencia de referencia: SwitchRECOMP antes que Yuzu/Suyu (2026-12-05)

Criterio acordado para futuras decisiones de backend: si una comparación requiere elegir una referencia de recompilación de Nintendo Switch, estudiar primero **SwitchRECOMP**. No tomar Yuzu/Suyu como base del proyecto ni introducir sus componentes por conveniencia. Esta preferencia no equivale a aprobar una integración automática de SwitchRECOMP: cada subsistema debe superar los requisitos de arquitectura, rendimiento, procedencia y licencia de Racing 8 DX Recomp.

### Inspección de la copia SwitchRECOMP-main.zip aportada

Se inspeccionó la copia local entregada en esta conversación, incluyendo `DEVELOPER_GUIDE.md`, `NOTICE.txt`, `CHANGELOG_v190.txt`, `switchrecomp.py`, `a64.py`, `codegen.py`, `runtime/cpu.h`, `runtime/gpu.h` y `runtime/entry.c`.

Hallazgos confirmados en esos archivos:

- El proyecto describe su flujo como AArch64 → C → módulo nativo: el traductor Python analiza los módulos y emite C; GCC compila el resultado antes de ejecutar el juego.
- `codegen.py` realiza descubrimiento de funciones a partir de rangos `.eh_frame`, símbolos, relocaciones, destinos BL y pistas; recupera bloques de control de flujo y emite funciones C.
- `switchrecomp.py` divide la salida en unidades de compilación y compila el módulo de juego por separado del runtime.
- `a64.py` comparte plantillas de instrucciones entre emisión estática y una ruta dinámica de fallback. El comentario del propio archivo indica que las instrucciones AdvSIMD menos comunes llaman a `swr_simd()`.
- `runtime/cpu.h` expone estado de CPU invitada, memoria, tabla de despacho y `CALLDYN`, que deriva a `swr_interp_entry` cuando no encuentra una función traducida.
- La guía del desarrollador describe un runtime HLE de Horizon y una GPU Maxwell emulada, con OpenGL general y renderer Vulkan opcional de Windows.

**Conclusión técnica:** SwitchRECOMP es una referencia más directamente alineada con la traducción AOT que un emulador tradicional, pero su configuración actual no cumple automáticamente nuestro objetivo estricto. Para Racing 8 DX Recomp habría que cerrar todas las rutas de fallback dinámico/intérprete, garantizar que cada instrucción y destino esté resuelto antes de generar el ejecutable, sustituir el modelo de GPU emulada por una ruta NVN-to-Vulkan propia y conservar un runtime limitado a las interfaces realmente usadas por MK8D.

### Licencias y procedencia

La copia inspeccionada declara AGPL-3.0 para SwitchRECOMP y un NOTICE con términos adicionales: mantener avisos y atribuciones, mostrar la pantalla de inicio/logo de SwitchRECOMP al iniciar el recompilador y cada juego derivado, y conservar el crédito visible. La guía también indica que los componentes de terceros mantienen licencias propias. El renderer `runtime/snxvk` se identifica como GPL-3.0; el changelog atribuye sus GPU engines, macro interpreter y decodificador ASTC a ports desde Eden/yuzu.

Por tanto:

- No copiar código de Yuzu/Eden ni importar esos módulos de GPU.
- No asumir que la licencia AGPL del núcleo cubre los componentes de terceros.
- Antes de incorporar cualquier archivo de SwitchRECOMP, revisar su licencia, NOTICE, historial/procedencia y obligaciones de distribución; registrar el análisis en el repositorio.
- Se puede estudiar el diseño, la cobertura de instrucciones, la estrategia de análisis y las técnicas de diagnóstico sin copiar código.

### Decisión de uso para Racing 8 DX Recomp

SwitchRECOMP queda como primera referencia externa para estudiar la traducción AArch64 AOT. No se adopta su runtime completo ni su GPU Maxwell emulada. Tampoco se sustituye el backend actual hasta que exista una comparación reproducible con el mismo build de MK8D y se demuestre:

1. Traducción estática completa, sin `CALLDYN`, intérprete, JIT ni helper que ejecute instrucciones invitadas durante el juego.
2. Resolución de ramas indirectas, imports, relocaciones, punteros a función y tablas de salto en build time; cualquier caso no resuelto debe fallar la compilación.
3. Equivalencia semántica de instrucciones mediante tests diferenciales y cobertura de los ejecutables MK8D objetivo.
4. ABI y loader propios compatibles con módulos múltiples.
5. Runtime propio y renderer NVN-to-Vulkan, sin emulación Maxwell ni dependencia de código de Yuzu/Eden.
6. Benchmarks reproducibles de compilación, memoria pico, tamaño de salida, tiempo de CPU por frame, 1% lows, GPU y RAM en el Intel N100.

Esta decisión actualiza la prioridad de investigación, no el estado de implementación: no se ha integrado ni validado todavía un backend SwitchRECOMP en este repositorio.


## Exporter ownership clarification — 2026-12-05

The repository's first-party C post-processing tools and module compiler must not be mistaken for the AArch64 translator. `app/src/setup_pipeline.cpp` invokes the separate `paths.exporter` executable to export NSO content and generate C; `BuildRunner` compiles the generated C into native host modules. Tools such as `recomp-chain.py`, `recomp-regcache.py`, `split_export.py` and `split_units.py` modify generated C after export. They do not decode raw AArch64 instructions or own the semantic translation. The actual exporter source is still external/Suyu-derived in the current integration.

See [EXPORTER_OWNERSHIP_BOUNDARY.md](EXPORTER_OWNERSHIP_BOUNDARY.md) for the source-by-source ownership map, evidence and migration sequence. This makes the next major milestone explicit: a first-party AArch64 decoder/lowering pipeline must replace `paths.exporter` before the project can be called independent.
