// SPDX-License-Identifier: GPL-3.0-or-later
#include "setup_pipeline.h"

#include <QStorageInfo>

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QFile>
#include <QProcess>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSaveFile>
#include <QThread>

#include "build_runner.h"
#include "game_package.h"
#include "nsp_info.h"
#include "verify_build.h"

namespace {
qint64 AvailableRam() { return BuildRunner::AvailableMemoryBytes(); }
bool Cancelled(const std::atomic<bool>* c) { return c && c->load(); }
QString FileText(const QString& path) {
    QFile f(path);
    return f.open(QIODevice::ReadOnly) ? QString::fromUtf8(f.readAll()).trimmed() : QString();
}
QString FileHash(const QString& path) {
    QFile f(path);
    QCryptographicHash hash(QCryptographicHash::Sha256);
    if (!f.open(QIODevice::ReadOnly) || !hash.addData(&f)) return {};
    return QString::fromLatin1(hash.result().toHex().left(16));
}
// Shader preparation (docs/PRECOMPILE.md): the engine creates the pipelines of a recorded list into the game's pipeline cache, so
// they are not compiled in a race the first time they are drawn. It runs as the game does (same settings, same cache folder), with the
// exporter's NSOs for the shaders inside the executable. Never fatal: the game still runs without it, compiling as it goes.
void PreparePipelines(const QString& list, const DataLayout& layout, const BuilderPaths& paths,
                      const std::function<void(int, const QString&)>& report, const std::atomic<bool>* cancel) {
    const GamePackage game = GamePackage::Installed(layout, DataLayout::ConfigRoot(), paths.engine, paths.engineVersion);
    QProcessEnvironment env = game.launchEnvironment();
    env.insert(QStringLiteral("KARTRECOMP_PRECOMPILE"), list);
    env.insert(QStringLiteral("KARTRECOMP_PRECOMPILE_EXEFS"), QDir(layout.exportDir()).filePath(QStringLiteral("nso")));
    QProcess p;
    p.setProcessChannelMode(QProcess::SeparateChannels);
    BuildRunner::DieWithParent(p);
    p.setProcessEnvironment(env);
    p.setWorkingDirectory(game.workingDirectory());
    p.start(paths.engine, game.launchArguments(false));
    if (!p.waitForStarted()) return;
    const auto readProgress = [&] {
        while (p.canReadLine()) {
            const auto parts = p.readLine().trimmed().split(' ');
            if (parts.value(0) == "PROGRESS") report(990 + parts.value(1).toInt() * 9 / 1000, QString::fromUtf8(parts.mid(2).join(' ')));
        }
    };
    while (!p.waitForFinished(200)) {
        if (Cancelled(cancel)) { p.kill(); p.waitForFinished(); return; }
        readProgress();
    }
    readProgress(); // what it wrote just before exiting
}
} // namespace

namespace {
/// The disk a path is (or would be) on: the closest parent that exists.
QString DiskOf(const QString& path) {
    QString probe = QDir::cleanPath(QFileInfo(path).absoluteFilePath());
    while (!QFileInfo::exists(probe)) {
        const QString parent = QFileInfo(probe).absolutePath();
        if (parent == probe) break;
        probe = parent;
    }
    return QStorageInfo(probe).rootPath();
}
} // namespace

qint64 BytesCopiedAcrossDisks(const SetupInputs& in, const DataLayout& layout) {
    if (in.decrypted()) return 0;
    qint64 total = 0;
    const auto add = [&](const QString& from, const QString& to) {
        const QFileInfo src(from);
        if (from.isEmpty() || !src.isFile()) return;
        if (QFileInfo(to).exists() && QFileInfo(to).canonicalFilePath() == src.canonicalFilePath()) return; // already in place
        if (DiskOf(from) != DiskOf(to)) total += src.size(); // QFile::rename fails across disks: the file is copied
    };
    add(in.base, layout.base());
    add(in.update, layout.update());
    for (const QString& d : in.dlc) add(d, layout.dlcDir() + "/" + QFileInfo(d).fileName());
    return total;
}

PipelineResult RunSetupPipeline(const SetupInputs& in, const DataLayout& layout, const BuilderPaths& paths,
                                const std::function<void(int, const QString&)>& progress, const std::atomic<bool>* cancel, const PipelineLimits& limits) {
    const auto report = [&](int permille, const QString& text) { if (progress) progress(permille, text); };
    QString missing;
    if (!paths.complete(&missing)) return {false, missing};
    if (!BuildRunner::ValidTargetTune())
        return {false, QStringLiteral("KARTRECOMP_TARGET_TUNE must be empty, generic, gracemont or alderlake")};
    if (!BuildRunner::ValidHotOptimization())
        return {false, QStringLiteral("KARTRECOMP_HOT_OPT must be -O2 or -O3")};

    report(0, QCoreApplication::translate("Messages", "Checking your files"));
    const auto reader = [&](const QString& p) { return ReadNspInfo(paths.exporter, p, in.keys); };
    if (const QString why = ValidateInputs(in, reader); !why.isEmpty()) return {false, why};
    // Each supported update has its own hot block list (data/mk8d-<version>/hot_blocks.txt); without one every block is compiled cold.
    const QString updateName = in.decrypted() ? DecryptedUpdateName(in.exefs) : UpdateName(reader(in.update).version);
    QString hotList = HotListFor(paths.hotList, updateName);
    if (!QFileInfo::exists(hotList)) hotList.clear();
    if (Cancelled(cancel)) return {false, QStringLiteral("Cancelled.")};
    const int jobs = BuildRunner::JobsForRam(AvailableRam(), QThread::idealThreadCount());
    if (jobs == 0) return {false, QCoreApplication::translate("Messages", "Not enough free memory: close other programs (the build needs at least 2 GiB free) and try again.")};
    // The build's work files (measured: 4.9 GB at the peak) go to the cache folder; the finished game (1.4 GB) and the installed files to
    // the data folder, plus the game files themselves when they are on another disk (copied there, then removed from where they were).
    if (!BuildRunner::HasDiskSpace(layout.cacheRoot, limits.cacheBytes))
        return {false, QCoreApplication::translate("Messages", "Not enough free disk space in %1: the build needs about 6 GB there.").arg(layout.cacheRoot)};
    const qint64 copied = limits.dataBytes > 0 ? BytesCopiedAcrossDisks(in, layout) : 0;
    // Cache and final modules coexist until after test boot. Two separate checks on the same filesystem
    // can both pass although their combined space is unavailable (especially small eMMC installations).
    const bool sameDisk = DiskOf(layout.cacheRoot) == DiskOf(layout.dataRoot);
    if (sameDisk && !BuildRunner::HasDiskSpace(layout.dataRoot, limits.cacheBytes + limits.dataBytes + copied)) {
        return {false, QCoreApplication::translate("Messages", "Not enough combined free disk space in %1 for build files and the installed game.").arg(layout.dataRoot)};
    }
    if (!BuildRunner::HasDiskSpace(layout.dataRoot, limits.dataBytes + copied)) {
        const double gb = static_cast<double>(limits.dataBytes + copied) / 1e9;
        return {false, copied > 0 ? QCoreApplication::translate("Messages", "Not enough free disk space in %1: the game needs about %2 GB there (your game files are on another disk and are copied over).").arg(layout.dataRoot).arg(gb, 0, 'f', 0)
                                  : QCoreApplication::translate("Messages", "Not enough free disk space in %1: the game needs about 2 GB there.").arg(layout.dataRoot)};
    }

    report(5, QCoreApplication::translate("Messages", "Installing your files"));
    if (const QString err = InstallInputs(in, layout); !err.isEmpty()) return {false, err};
    QDir(layout.moduleDir()).removeRecursively(); // a half-finished earlier build must not look built
    QDir(layout.exportDir()).removeRecursively(); // always regenerated (about 2 s): never mix two exports
    QDir().mkpath(layout.exportDir());

    report(10, QCoreApplication::translate("Messages", "Reading the game"));
    {
        QProcess ex;
        ex.setProcessChannelMode(QProcess::SeparateChannels);
        BuildRunner::DieWithParent(ex);
        QStringList args{"--base", layout.base(), "--update", layout.update(), "--keys", layout.keysFile(), "--out", layout.exportDir(), "--progress-fd", "1"};
        if (in.decrypted()) args = {"--exefs", layout.decryptedExefs(), "--out", layout.exportDir(), "--progress-fd", "1"};
        for (const QString& p : in.patches) args << "--patch" << p;
        if (BuildRunner::FastCode()) {
            args << "--native-calls" << "--chain-cond";
            // Regions: the hot blocks of one game function become one C function (docs/NATIVE_ENGINE.md "Regions").
            if (!hotList.isEmpty() && qEnvironmentVariable("KARTRECOMP_NO_REGIONS") != QLatin1String("1")) args << "--regions" << hotList;
        } // --fast-entry (two functions per block) measured no gain and 9% bigger modules: off
        // 3.0.4 and 4.0.1 are built with block hooks: CTGP DX's extra cups are host hooks on game blocks
        // (core/arm/recomp/kart_hook_trace.cpp, per-build addresses); without them CTGP DX's cups do nothing (issue #28).
        if (updateName == QLatin1String("3.0.4") || updateName == QLatin1String("4.0.1")) {
            QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
            env.insert(QStringLiteral("SUYU_RECOMP_BLOCK_HOOKS"), QStringLiteral("1"));
            ex.setProcessEnvironment(env);
            // CTGP DX (docs/CTGP_PORT.md): its hooks sit on exact instructions, so the build starts a block at each of them
            // (data/mk8d-<version>/ctgp_roots.txt, next to the hot block list). Harmless without CTGP: unused hooks cost nothing.
            const QString roots = QFileInfo(HotListFor(paths.hotList, updateName)).dir().filePath(QStringLiteral("ctgp_roots.txt"));
            if (QFileInfo::exists(roots)) args << "--roots" << roots;
        }
        ex.start(paths.exporter, args);
        if (!ex.waitForStarted()) return {false, QCoreApplication::translate("Messages", "Cannot start the exporter (%1).").arg(paths.exporter)};
        while (!ex.waitForFinished(200)) {
            if (Cancelled(cancel)) { ex.kill(); ex.waitForFinished(); return {false, QStringLiteral("Cancelled.")}; }
            while (ex.canReadLine()) {
                const auto parts = ex.readLine().trimmed().split(' ');
                if (parts.value(0) == "PROGRESS") report(10 + parts.value(1).toInt() * 90 / 100, QString::fromUtf8(parts.mid(2).join(' ')));
            }
        }
        if (ex.exitCode() != 0) {
            const QString err = QString::fromLocal8Bit(ex.readAllStandardError()).trimmed();
            return {false, QCoreApplication::translate("Messages", "Reading the game failed: %1").arg(err.isEmpty() ? QCoreApplication::translate("Messages", "exit code %1").arg(ex.exitCode()) : err)};
        }
    }

    BuildPlan plan;
    plan.useToolchain(paths.toolchain);
    plan.exportDir = layout.exportDir();
    plan.workDir = layout.workDir();
    plan.outDir = layout.moduleDir();
    plan.hotList = hotList;
    plan.jobs = jobs;
    {
        QFile list(QDir(layout.exportDir()).filePath("code_patches.txt"));
        if (list.open(QIODevice::ReadOnly)) plan.codePatches = list.readAll();
    }
    plan.stamp = paths.engineVersion + "|" + FileText(paths.toolchain + "/TOOLCHAIN_VERSION") + "|" + FileHash(hotList) + "|" + updateName + (BuildRunner::DirectMemory() ? "|hot-O3-fast2" : BuildRunner::FastCode() ? "|hot-O3-fast2-nodm" : "|hot-O3");
    if (!BuildRunner::TargetTune().isEmpty()) plan.stamp += "|tune " + BuildRunner::TargetTune();
    if (BuildRunner::HotOptimization() != QLatin1String("-O3")) plan.stamp += "|hot " + BuildRunner::HotOptimization();
    if (qEnvironmentVariable("KARTRECOMP_NO_PGO") == QLatin1String("1")) plan.stamp += "|no-pgo";
    // BuildRunner's KARTRECOMP_EXTRA_* flags rebuild the game when they change, and leave the stamp alone when unset.
    const QString extra = qEnvironmentVariable("KARTRECOMP_EXTRA_CFLAGS") + "|" + qEnvironmentVariable("KARTRECOMP_EXTRA_LDFLAGS");
    if (extra != "|") plan.stamp += "|extra " + extra;
    // A clang profile of the game code next to the hot list (data/mk8d-<version>/game.profdata). It is recorded on fast code (with or
    // without direct memory), so only fast code uses it. Functions whose code no longer matches the profile are compiled without it
    // (each one warns under -Wbackend-plugin, silenced: there would be one line per function).
    const QString profile = QFileInfo(hotList).dir().filePath(QStringLiteral("game.profdata"));
    const bool usePgo = qEnvironmentVariable("KARTRECOMP_NO_PGO") != QLatin1String("1") &&
                        !hotList.isEmpty() && BuildRunner::FastCode() && QFileInfo::exists(profile);
    if (usePgo) {
        plan.compileArgs << "-fprofile-use=" + profile << QStringLiteral("-Wno-backend-plugin");
        plan.stamp += "|pgo " + FileHash(profile);
    }
    const auto built = BuildRunner::Build(plan, [&](int done, int total, const QString& what) {
        report(100 + 850 * done / std::max(total, 1), QCoreApplication::translate("Messages", "Compiling %1 of %2: %3").arg(done).arg(total).arg(what));
    }, cancel);
    if (!built.ok) return {false, built.message};

    // The engine makes the same changes to the loaded code (the code guard compares it with the translation).
    QFile::remove(QDir(layout.moduleDir()).filePath("code_patches.txt"));
    if (!plan.codePatches.isEmpty() && !QFile::copy(QDir(layout.exportDir()).filePath("code_patches.txt"), QDir(layout.moduleDir()).filePath("code_patches.txt")))
        return {false, QCoreApplication::translate("Messages", "Cannot write the code patch list into %1.").arg(layout.moduleDir())};

    // A failed or interrupted test boot must never mark a game as installed.
    const QString pendingPath = layout.moduleDir() + "/module.pending.json";
    struct PendingCleanup {
        QString path;
        ~PendingCleanup() { QFile::remove(path); }
    } pendingCleanup{pendingPath};
    const QByteArray manifestBytes = QJsonDocument(QJsonObject{
        {"engineVersion", paths.engineVersion}, {"update", updateName},
        {"modules", QJsonArray::fromStringList(built.modules)}
    }).toJson(QJsonDocument::Compact);
    {
        QSaveFile pending(pendingPath);
        if (!pending.open(QIODevice::WriteOnly) || pending.write(manifestBytes) != manifestBytes.size() || !pending.commit())
            return {false, QStringLiteral("Cannot write module.pending.json")};
    }

    report(950, QCoreApplication::translate("Messages", "Testing the game"));
    const VerifyResult verdict = VerifyBuild(paths.engine, layout, 150, cancel);
    if (!verdict.ok) return {false, verdict.message};

    // Before the build files go: the list's "exefs:" shaders are read from the exporter's NSOs.
    const QString pipelineList = QFileInfo(HotListFor(paths.hotList, updateName)).dir().filePath(QStringLiteral("pipelines.txt"));
    if (!in.skipPipelinePrecompile && QFileInfo::exists(pipelineList) && !Cancelled(cancel)) {
        report(990, QCoreApplication::translate("Messages", "Preparing the shaders"));
        PreparePipelines(pipelineList, layout, paths, report, cancel);
    }
    if (Cancelled(cancel)) return {false, QStringLiteral("Cancelled.")};

    if (in.deleteBuildFiles) {
        // Space saving: the game runs from the module folder; the exporter's output and the compile work folder are only for the
        // next (incremental) build.
        QDir(layout.exportDir()).removeRecursively();
        QDir(layout.workDir()).removeRecursively();
    }

    // Local experiment provenance; never share this file with generated game modules.
    // Record requested options separately from extra overrides, which may supersede them.
    const QJsonObject variant{
        {"schema", 1}, {"engineVersion", paths.engineVersion}, {"update", updateName},
        {"targetArch", BuildRunner::TargetArch()}, {"targetTune", BuildRunner::TargetTune()}, {"hotOpt", BuildRunner::HotOptimization()},
        {"coldOpt", qEnvironmentVariable("KARTRECOMP_COLD_OPT", QStringLiteral("-O0"))},
        {"fastCode", BuildRunner::FastCode()}, {"directMemory", BuildRunner::DirectMemory()},
        {"regions", BuildRunner::FastCode() && !hotList.isEmpty() && qEnvironmentVariable("KARTRECOMP_NO_REGIONS") != QLatin1String("1")},
        {"pgoRequested", usePgo}, {"profileHash16", usePgo ? FileHash(profile) : QString()},
        {"hotListHash16", FileHash(hotList)}, {"extraCflags", qEnvironmentVariable("KARTRECOMP_EXTRA_CFLAGS")},
        {"extraLdflags", qEnvironmentVariable("KARTRECOMP_EXTRA_LDFLAGS")},
        {"toolchainVersion", FileText(paths.toolchain + "/TOOLCHAIN_VERSION")},
        {"pipelinePrecompileSkipped", in.skipPipelinePrecompile},
        {"testBootPassed", true}
    };
    QSaveFile metadata(layout.moduleDir() + "/build-variant.json");
    const QByteArray metadataBytes = QJsonDocument(variant).toJson();
    if (!metadata.open(QIODevice::WriteOnly) || metadata.write(metadataBytes) != metadataBytes.size() || !metadata.commit())
        return {false, QStringLiteral("Cannot write build-variant.json")};

    QSaveFile stamp(layout.moduleDir() + "/module.json");
    if (!stamp.open(QIODevice::WriteOnly) || stamp.write(manifestBytes) != manifestBytes.size() || !stamp.commit())
        return {false, QCoreApplication::translate("Messages", "Cannot write %1.").arg(stamp.fileName())};
    report(1000, QCoreApplication::translate("Messages", "The game is built"));
    return {true, {}};
}
