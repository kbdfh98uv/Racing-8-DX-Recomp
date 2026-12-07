// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QProcessEnvironment>
#include <QThread>
#include <cstdint>
#ifdef Q_OS_LINUX
#include <unistd.h>
#elif defined(Q_OS_WIN)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif
namespace LowSpecProfile {
inline constexpr std::uint64_t RamLimit = 6ull * 1024 * 1024 * 1024;
constexpr bool Recommended(int threads, std::uint64_t bytes) {
    return (threads > 0 && threads <= 4) || (bytes > 0 && bytes <= RamLimit);
}
inline std::uint64_t PhysicalRam() {
#ifdef Q_OS_LINUX
    const long pages = sysconf(_SC_PHYS_PAGES);
    const long size = sysconf(_SC_PAGESIZE);
    if (pages > 0 && size > 0) return std::uint64_t(pages) * std::uint64_t(size);
#elif defined(Q_OS_WIN)
    MEMORYSTATUSEX status{};
    status.dwLength = sizeof(status);
    if (GlobalMemoryStatusEx(&status)) return status.ullTotalPhys;
#endif
    return 0;
}
inline bool Detect() { return Recommended(QThread::idealThreadCount(), PhysicalRam()); }
inline void Apply(QProcessEnvironment& env, bool enabled) {
    if (!enabled) {
        env.insert(QStringLiteral("KARTRECOMP_LOW_SPEC"), QStringLiteral("0"));
        return;
    }
    env.insert(QStringLiteral("KARTRECOMP_LOW_SPEC"), QStringLiteral("1"));
    env.insert(QStringLiteral("KARTRECOMP_NATIVE_DEVICE_CONTEXT"), QStringLiteral("1"));
    if (!env.contains(QStringLiteral("KARTRECOMP_LOW_SPEC_RT")))
        env.insert(QStringLiteral("KARTRECOMP_LOW_SPEC_RT"), QStringLiteral("540"));
}
inline void ApplyEffects(QProcessEnvironment& env, int quality) {
    if (env.value(QStringLiteral("KARTRECOMP_LOW_SPEC")) != QStringLiteral("1")) return;
    const QString names[] = {QStringLiteral("minimum"), QStringLiteral("medium"), QStringLiteral("original")};
    const QString particles[] = {QStringLiteral("0.35"), QStringLiteral("0.65"), QStringLiteral("1.0")};
    const int q = quality >= 0 && quality <= 2 ? quality : 0;
    if (!env.contains(QStringLiteral("KARTRECOMP_LOW_SPEC_EFFECTS")))
        env.insert(QStringLiteral("KARTRECOMP_LOW_SPEC_EFFECTS"), names[q]);
    // Exposed budget preference; only verified secondary emitters may consume it.
    if (!env.contains(QStringLiteral("KARTRECOMP_LOW_SPEC_PARTICLES")))
        env.insert(QStringLiteral("KARTRECOMP_LOW_SPEC_PARTICLES"), particles[q]);
    const auto setDefault = [&](const QString& key, const QString& value) {
        if (!env.contains(key)) env.insert(key, value);
    };
    setDefault(QStringLiteral("KARTRECOMP_NATIVE_PIPELINE_WORKERS"), QStringLiteral("3"));
    setDefault(QStringLiteral("KARTRECOMP_NATIVE_TEXTURE_WORKERS"), QStringLiteral("2"));
    setDefault(QStringLiteral("KARTRECOMP_UPLOAD_THREADS"), QStringLiteral("1"));
    setDefault(QStringLiteral("KARTRECOMP_SNAP_THREADS"), QStringLiteral("1"));
}
} // namespace LowSpecProfile
