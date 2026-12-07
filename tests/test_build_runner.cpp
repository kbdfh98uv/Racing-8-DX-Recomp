// SPDX-License-Identifier: GPL-3.0-or-later
#include <QtTest>

#include "test_support.h"
#include <thread>
#include <algorithm>

#include "build_runner.h"
#include "compiler_sha256.h"
#include <QCryptographicHash>
#include <QElapsedTimer>

class TestBuildRunner : public QObject {
    Q_OBJECT
private slots:
    void acceleratedCompilerDigestMatchesQt() {
        QTemporaryDir dir;
        QFile file(dir.filePath("compiler.bin"));
        QVERIFY(file.open(QIODevice::ReadWrite));
        KartCompilerHash::Digest digest{};
        for (int size : {0, 1, 63, 64, 65, 65535, 65536, 65537, 1048576}) {
            QVERIFY(file.resize(0));
            QVERIFY(file.seek(0));
            QByteArray bytes(size, '\0');
            for (int i = 0; i < size; ++i) bytes[i] = char(i * 31u + (i >> 7));
            QCOMPARE(file.write(bytes), qint64(size));
            QVERIFY(file.flush());
            const qint64 pos = file.pos();
            if (!KartCompilerHash::KernelSha256(file.handle(), digest)) QSKIP("kernel SHA256 unavailable; Qt fallback remains active");
            QCOMPARE(file.pos(), pos);
            QCOMPARE(QByteArray(reinterpret_cast<const char*>(digest.data()), digest.size()),
                     QCryptographicHash::hash(bytes, QCryptographicHash::Sha256));
        }
        QVERIFY(!KartCompilerHash::KernelSha256(-1, digest));
        // Real timed A/B, same file and digest, bounded memory; no CI speed threshold.
        QVERIFY(file.resize(0));
        QVERIFY(file.seek(0));
        QByteArray chunk(1024 * 1024, 'x');
        for (int i = 0; i < 64; ++i) {
            chunk[0] = char(i);
            QCOMPARE(file.write(chunk), qint64(chunk.size()));
        }
        QVERIFY(file.flush());
        QList<qint64> kernel, qt;
        for (int i = 0; i < 5; ++i) {
            QByteArray reference;
            const auto runQt = [&] {
                QVERIFY(file.seek(0));
                QCryptographicHash hash(QCryptographicHash::Sha256);
                QElapsedTimer timer; timer.start();
                QVERIFY(hash.addData(&file));
                qt.append(timer.nsecsElapsed());
                reference = hash.result();
            };
            const auto runKernel = [&] {
                QElapsedTimer timer; timer.start();
                QVERIFY(KartCompilerHash::KernelSha256(file.handle(), digest));
                kernel.append(timer.nsecsElapsed());
            };
            if (i % 2) { runQt(); runKernel(); } else { runKernel(); runQt(); }
            QCOMPARE(QByteArray(reinterpret_cast<const char*>(digest.data()), digest.size()), reference);
        }
        QCOMPARE(kernel.size(), 5);
        QCOMPARE(qt.size(), 5);
        std::sort(kernel.begin(), kernel.end());
        std::sort(qt.begin(), qt.end());
        qInfo("COMPILER_HASH_AB bytes=67108864 kernel_ns=%lld qt_ns=%lld",
              static_cast<long long>(kernel[2]), static_cast<long long>(qt[2]));
    }
    void modulesNameFollowThePlatform() {
#ifdef Q_OS_WIN
        QCOMPARE(BuildRunner::ModuleFileName("image"), QString("recompiled_image.dll"));
#else
        QCOMPARE(BuildRunner::ModuleFileName("image"), QString("recompiled_image.so"));
#endif
    }
    void jobsFollowFreeRamAtTwoGigabytesEach() {
        constexpr qint64 GiB = 1024LL * 1024 * 1024;
        QCOMPARE(BuildRunner::JobsForRam(64 * GiB, 32), 27);
        QCOMPARE(BuildRunner::JobsForRam(8 * GiB, 32), 4);
        QCOMPARE(BuildRunner::JobsForRam(3 * GiB, 8), 1);
    }
    void jobsUseAtMostEightyFivePercentOfTheLogicalThreads() {
        constexpr qint64 GiB = 1024LL * 1024 * 1024;
        QCOMPARE(BuildRunner::JobsForRam(64 * GiB, 24), 20); // hyper-threads count: 24 logical threads -> 20 jobs, not 12
        QCOMPARE(BuildRunner::JobsForRam(64 * GiB, 8), 6);
        QCOMPARE(BuildRunner::JobsForRam(64 * GiB, 4), 3);
        QCOMPARE(BuildRunner::JobsForRam(64 * GiB, 2), 1);
        QCOMPARE(BuildRunner::JobsForRam(64 * GiB, 1), 1);
    }
    void compileJobsAreOrderedHotFirstThenBiggestFirst() {
        QTemporaryDir dir;
        const auto make = [&](const char* name, int bytes) {
            QFile f(dir.filePath(name));
            if (f.open(QIODevice::WriteOnly)) f.write(QByteArray(bytes, 'x'));
            f.close();
            return CompileJob{f.fileName(), {}, {}, {}, false};
        };
        CompileJob small = make("small.c", 10), big = make("big.c", 5000), hotSmall = make("hot_small.c", 20);
        hotSmall.hot = true;
        QList<const CompileJob*> jobs{&small, &hotSmall, &big};
        BuildRunner::OrderForScheduling(jobs);
        QCOMPARE(jobs, (QList<const CompileJob*>{&hotSmall, &big, &small}));
    }
    void hotOptimizationChangesOnlyHotTierAndRejectsInvalidValue() {
        const QByteArray previous = qgetenv("KARTRECOMP_HOT_OPT");
        qunsetenv("KARTRECOMP_HOT_OPT");
        const auto original = BuildRunner::PlanCompileJobs("src", "obj", {"cold.c", "hot.c"}, {"hot.c"});
        qputenv("KARTRECOMP_HOT_OPT", "-O2");
        const auto candidate = BuildRunner::PlanCompileJobs("src", "obj", {"cold.c", "hot.c"}, {"hot.c"});
        const bool valid = BuildRunner::ValidHotOptimization();
        qputenv("KARTRECOMP_HOT_OPT", "-Ofast");
        const auto invalid = BuildRunner::Build({}, nullptr);
        if (previous.isNull()) qunsetenv("KARTRECOMP_HOT_OPT");
        else qputenv("KARTRECOMP_HOT_OPT", previous);
        QVERIFY(valid);
        QVERIFY(!invalid.ok);
        QVERIFY(invalid.message.contains("KARTRECOMP_HOT_OPT"));
        QCOMPARE(original[0].args, candidate[0].args);
        QVERIFY(original[1].args.contains("-O3"));
        QVERIFY(!candidate[1].args.contains("-O3"));
        QVERIFY(candidate[1].args.contains("-O2"));
        QVERIFY(candidate[1].args.contains("-fno-fast-math"));
        QVERIFY(candidate[1].args.contains("-ffp-contract=off"));
    }
    void targetArchOverrideIsRestrictedToDetectedHostLevel() {
        const QByteArray previous = qgetenv("KARTRECOMP_TARGET_ARCH");
        qunsetenv("KARTRECOMP_TARGET_ARCH");
        const QString detected = BuildRunner::TargetArch();
        const auto jobs = [] { return BuildRunner::PlanCompileJobs("src", "obj", {"cold.c", "hot.c"}, {"hot.c"}); };

        qputenv("KARTRECOMP_TARGET_ARCH", "x86-64");
        const auto baseline = jobs();
        QCOMPARE(BuildRunner::TargetArch(), QString("x86-64"));
        QVERIFY(BuildRunner::ValidTargetArch());
        QVERIFY(baseline[1].args.contains("-march=x86-64"));

        if (detected == QLatin1String("x86-64-v2") || detected == QLatin1String("x86-64-v3")) {
            qputenv("KARTRECOMP_TARGET_ARCH", "x86-64-v2");
            const auto v2 = jobs();
            QCOMPARE(BuildRunner::TargetArch(), QString("x86-64-v2"));
            QVERIFY(BuildRunner::ValidTargetArch());
            QVERIFY(v2[1].args.contains("-march=x86-64-v2"));
        }

        if (detected == QLatin1String("x86-64-v3")) {
            qputenv("KARTRECOMP_TARGET_ARCH", "x86-64-v3");
            const auto v3 = jobs();
            QCOMPARE(BuildRunner::TargetArch(), QString("x86-64-v3"));
            QVERIFY(BuildRunner::ValidTargetArch());
            QVERIFY(v3[1].args.contains("-march=x86-64-v3"));
        } else {
            qputenv("KARTRECOMP_TARGET_ARCH", "x86-64-v3");
            QCOMPARE(BuildRunner::TargetArch(), detected);
            QVERIFY(!BuildRunner::ValidTargetArch());
        }

        qputenv("KARTRECOMP_TARGET_ARCH", "native");
        const auto invalid = BuildRunner::Build({}, nullptr);
        QVERIFY(!BuildRunner::ValidTargetArch());
        QVERIFY(!invalid.ok);
        QVERIFY(invalid.message.contains("KARTRECOMP_TARGET_ARCH"));

        if (previous.isNull()) qunsetenv("KARTRECOMP_TARGET_ARCH");
        else qputenv("KARTRECOMP_TARGET_ARCH", previous);
    }
    void targetTuneIsExplicitAndKeepsIsaAndFloatingPointFlags() {
        const QByteArray previous = qgetenv("KARTRECOMP_TARGET_TUNE");
        const auto jobs = [] { return BuildRunner::PlanCompileJobs("src", "obj", {"cold.c", "hot.c"}, {"hot.c"}); };
        qunsetenv("KARTRECOMP_TARGET_TUNE");
        const auto baseline = jobs();
        qputenv("KARTRECOMP_TARGET_TUNE", "gracemont");
        const auto candidate = jobs();
        const bool accepted = BuildRunner::ValidTargetTune();
        qputenv("KARTRECOMP_TARGET_TUNE", "generic");
        const bool generic = BuildRunner::ValidTargetTune();
        qputenv("KARTRECOMP_TARGET_TUNE", "alderlake");
        const bool alderlake = BuildRunner::ValidTargetTune();
        qputenv("KARTRECOMP_TARGET_TUNE", "native -Ofast");
        const auto invalid = BuildRunner::Build({}, nullptr);
        if (previous.isNull()) qunsetenv("KARTRECOMP_TARGET_TUNE");
        else qputenv("KARTRECOMP_TARGET_TUNE", previous);
        QVERIFY(accepted && generic && alderlake);
        QVERIFY(!invalid.ok);
        QVERIFY(invalid.message.contains("KARTRECOMP_TARGET_TUNE"));
        QCOMPARE(candidate.size(), baseline.size());
        for (qsizetype i = 0; i < candidate.size(); ++i) {
            QStringList args = candidate[i].args;
            QCOMPARE(args.removeAll("-mtune=gracemont"), qsizetype(1));
            QCOMPARE(args, baseline[i].args);
            QVERIFY(args.contains("-ffp-contract=off"));
            QVERIFY(args.contains("-fno-fast-math"));
        }
    }
    void refusesBelowTwoGigabytesFree() {
        constexpr qint64 GiB = 1024LL * 1024 * 1024;
        QCOMPARE(BuildRunner::JobsForRam(GiB + GiB / 2, 8), 0);
        QCOMPARE(BuildRunner::JobsForRam(2 * GiB + GiB / 2, 8), 1); // from 2 GB one job at a time (#52)
    }
    void diskSpaceCheckFailsForAnImpossibleRequest() {
        QTemporaryDir dir;
        QVERIFY(BuildRunner::HasDiskSpace(dir.path(), 1024));
        QVERIFY(!BuildRunner::HasDiskSpace(dir.path(), 10LL * 1024 * 1024 * 1024 * 1024));
    }
    void diskSpaceIsMeasuredOnTheClosestExistingParentOfAFolderNotYetCreated() {
        QTemporaryDir dir;
        QVERIFY(BuildRunner::HasDiskSpace(dir.filePath("not/yet/created"), 1024));
        QVERIFY(!BuildRunner::HasDiskSpace(dir.filePath("not/yet/created"), 10LL * 1024 * 1024 * 1024 * 1024));
    }
    void objectsAreReusedUntilTheirSourceOrOptionsChange() {
        NEEDS_SH();
        QTemporaryDir dir;
        const auto touch = [&](const QString& rel, const QByteArray& text = {}) {
            QDir().mkpath(QFileInfo(dir.filePath(rel)).absolutePath());
            QFile f(dir.filePath(rel));
            f.open(QIODevice::WriteOnly);
            f.write(text);
        };
        const QByteArray unit = "static uint32_t recomp_gg_seen[4];\nvoid blk_main_0000000000000000(GuestContext* c){\n}\nconst struct _recomp_ent _seg_main_0[] = {\n};\n";
        touch("export/main/recomp_export.c");
        touch("export/main/recomp_runtime.c");
        touch("export/main/src/recompiled_main.c");
        touch("export/main/src/recompiled_main_0.c", unit);
        // A compiler that writes its output and counts its runs (links have no -c).
        touch("fakecc", "#!/bin/sh\nout=; c=; for a in \"$@\"; do [ \"$a\" = -c ] && c=1; done\nwhile [ $# -gt 0 ]; do [ \"$1\" = -o ] && out=\"$2\"; shift; done\n"
                        "echo o > \"$out\"\n[ -n \"$c\" ] && echo run >> \"$(dirname \"$0\")/runs\"\nexit 0\n");
        QFile::setPermissions(dir.filePath("fakecc"), QFile::permissions(dir.filePath("fakecc")) | QFileDevice::ExeOwner);
        const auto runs = [&] {
            QFile f(dir.filePath("runs"));
            return f.open(QIODevice::ReadOnly) ? f.readAll().count('\n') : 0;
        };
        BuildPlan plan;
        plan.exportDir = dir.filePath("export");
        plan.workDir = dir.filePath("work");
        plan.outDir = dir.filePath("out");
        plan.compiler = dir.filePath("fakecc");
        plan.stamp = "engine-1";
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        const auto first = runs();
        QVERIFY(first > 0);
        touch("work/main/obj/old-object.o"); // left by an earlier layout
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), first);                                             // nothing changed: nothing compiled
        QVERIFY(!QFile::exists(dir.filePath("work/main/obj/old-object.o"))); // and what no piece owns is removed
        plan.stamp = "engine-2"; // a new engine version with the same generated code
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), first);                                             // the objects are still valid
        touch("export/main/src/recompiled_main_0.c", unit + "/* changed */\n");
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QVERIFY(runs() > first && runs() < 2 * first);                       // only the pieces with the change
        const auto second = runs();
        touch("export/main/recomp_runtime.h", "/* the header every piece includes */\n");
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), second + first);                                    // a header change compiles everything again
        plan.compileArgs << "-DSOMETHING=1";
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), second + 2 * first);                                // and so do other options
        const QString profile = dir.filePath("game.profdata");
        touch("game.profdata", "profile-A");
        plan.compileArgs << "-fprofile-use=" + profile;
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        const auto profiled = runs();
        QCOMPARE(profiled, second + 3 * first);
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled);
        touch("game.profdata", "profile-B"); // same filename AND size, different contents
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled + first);
        QFile compiler(plan.compiler);
        QVERIFY(compiler.open(QIODevice::ReadOnly));
        QByteArray script = compiler.readAll();
        compiler.close();
        const auto oldSize = script.size();
        QVERIFY(script.contains("echo o >"));
        script.replace("echo o >", "echo p >");
        QCOMPARE(script.size(), oldSize);
        touch("fakecc", script);
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled + 2 * first);
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled + 2 * first);
        plan.compileArgs << "-I" + dir.filePath("alternate-headers");
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled + 3 * first);
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled + 3 * first);
        plan.compileArgs << "--sysroot=" + dir.filePath("alternate-sysroot");
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled + 4 * first);
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), profiled + 4 * first);
        // A tune-only change invalidates every object; unchanged tune resumes without recompilation.
        const QByteArray oldTune = qgetenv("KARTRECOMP_TARGET_TUNE");
        qputenv("KARTRECOMP_TARGET_TUNE", oldTune == "gracemont" ? "generic" : "gracemont");
        const auto tuned = BuildRunner::Build(plan, nullptr);
        const auto tunedRuns = runs();
        const auto resumed = BuildRunner::Build(plan, nullptr);
        const auto resumedRuns = runs();
        if (oldTune.isNull()) qunsetenv("KARTRECOMP_TARGET_TUNE");
        else qputenv("KARTRECOMP_TARGET_TUNE", oldTune);
        QVERIFY(tuned.ok && resumed.ok);
        QCOMPARE(tunedRuns, profiled + 5 * first);
        QCOMPARE(resumedRuns, tunedRuns);
        QVERIFY(BuildRunner::Build(plan, nullptr).ok);
        QCOMPARE(runs(), tunedRuns + first);
    }
    void oneJobBuildLinksModulesSerially() {
        NEEDS_SH();
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto write = [&](const QString& rel, const QByteArray& contents = {}) {
            const QString path = dir.filePath(rel);
            QDir().mkpath(QFileInfo(path).absolutePath());
            QFile f(path);
            if (!f.open(QIODevice::WriteOnly)) return false;
            return f.write(contents) == contents.size();
        };
        for (const QString& module : {QStringLiteral("main"), QStringLiteral("sdk")}) {
            const QString prefix = "export/" + module + "/";
            QVERIFY(write(prefix + "recomp_export.c"));
            QVERIFY(write(prefix + "recomp_runtime.c"));
            QVERIFY(write(prefix + "src/recompiled_" + module + ".c"));
            const QByteArray name = module.toUtf8();
            QVERIFY(write(prefix + "src/recompiled_" + module + "_0.c",
                "static uint32_t recomp_gg_seen[4];\nvoid blk_" + name +
                "_0000000000000000(GuestContext* c){\n}\nconst struct _recomp_ent _seg_" + name + "_0[] = {\n};\n"));
        }
        // Any overlapping link processes fail deterministically rather than silently using more RAM.
        QVERIFY(write("fakecc",
            "#!/bin/sh\n"
            "root=$(dirname \"$0\")\n"
            "out=; compile=; threads=\n"
            "while [ $# -gt 0 ]; do\n"
            "  case \"$1\" in -c) compile=1;; -o) shift; out=$1;; -Wl,--threads=*) threads=$1;; esac\n"
            "  shift\n"
            "done\n"
            "if [ -z \"$compile\" ]; then\n"
            "  [ \"$threads\" = '-Wl,--threads=1' ] || exit 8\n"
            "  mkdir \"$root/link-lock\" || exit 9\n"
            "  trap 'rmdir \"$root/link-lock\"' EXIT\n"
            "  sleep 0.2\n"
            "  echo linked >> \"$root/links\"\n"
            "fi\n"
            "echo object > \"$out\"\n"));
        QFile fake(dir.filePath("fakecc"));
        QVERIFY(fake.setPermissions(fake.permissions() | QFileDevice::ExeOwner));
        BuildPlan plan;
        plan.exportDir = dir.filePath("export");
        plan.workDir = dir.filePath("work");
        plan.outDir = dir.filePath("out");
        plan.compiler = fake.fileName();
        plan.jobs = 1;
        const auto result = BuildRunner::Build(plan, nullptr);
        QVERIFY2(result.ok, qPrintable(result.message));
        QFile links(dir.filePath("links"));
        QVERIFY(links.open(QIODevice::ReadOnly));
        QCOMPARE(links.readAll().count('\n'), 2);
        QVERIFY(QFileInfo::exists(dir.filePath("out/" + BuildRunner::ModuleFileName("image"))));
        QVERIFY(QFileInfo::exists(dir.filePath("out/" + BuildRunner::ModuleFileName("sdk"))));
    }
    void cancelStopsTheRunningCompilerPromptly() {
        NEEDS_SH();
        QTemporaryDir dir;
        const auto touch = [&](const QString& rel, const QByteArray& text = {}) {
            QDir().mkpath(QFileInfo(dir.filePath(rel)).absolutePath());
            QFile f(dir.filePath(rel));
            f.open(QIODevice::WriteOnly);
            f.write(text);
        };
        touch("export/main/recomp_export.c");
        touch("export/main/recomp_runtime.c");
        touch("export/main/src/recompiled_main.c");
        touch("export/main/src/recompiled_main_0.c", "static uint32_t recomp_gg_seen[4];\nvoid blk_main_0000000000000000(GuestContext* c){\n}\nconst struct _recomp_ent _seg_main_0[] = {\n};\n");
        touch("fakecc", ("#!/bin/sh\necho $$ >> " + dir.filePath("pids") + "\nexec sleep 30\n").toLocal8Bit());
        QFile::setPermissions(dir.filePath("fakecc"), QFile::permissions(dir.filePath("fakecc")) | QFileDevice::ExeOwner);
        BuildPlan plan;
        plan.exportDir = dir.filePath("export");
        plan.workDir = dir.filePath("work");
        plan.outDir = dir.filePath("out");
        plan.compiler = dir.filePath("fakecc");
        plan.jobs = 2;
        std::atomic<bool> cancel{false};
        std::thread stopper([&] { QThread::msleep(600); cancel = true; });
        QElapsedTimer t;
        t.start();
        const auto r = BuildRunner::Build(plan, nullptr, &cancel);
        stopper.join();
        QVERIFY2(t.elapsed() < 6000, "cancel did not stop the compilers");
        QVERIFY(!r.ok);
        QVERIFY(r.message.contains("ancel"));
        QFile pids(dir.filePath("pids"));
        QVERIFY(pids.open(QIODevice::ReadOnly));
        for (const QByteArray& pid : pids.readAll().split('\n'))
            if (!pid.trimmed().isEmpty()) QVERIFY2(!QFileInfo::exists("/proc/" + pid.trimmed()), "a compiler is still running after cancel");
    }
    void aCompilerKilledBySignalIsReportedAsOutOfMemory() {
        NEEDS_SH();
        QTemporaryDir dir;
        QDir(dir.path()).mkpath("src");
        QFile(dir.filePath("src/a.c")).open(QIODevice::WriteOnly);
        QFile fake(dir.filePath("fakecc"));
        fake.open(QIODevice::WriteOnly);
        fake.write("#!/bin/sh\nkill -9 $$\n");
        fake.close();
        fake.setPermissions(fake.permissions() | QFileDevice::ExeOwner);
        auto jobs = BuildRunner::PlanCompileJobs(dir.filePath("src"), dir.filePath("obj"), {"a.c"}, {});
        QString err;
        QVERIFY(!BuildRunner::RunCompileJob(dir.filePath("fakecc"), jobs[0], &err));
        QVERIFY2(err.contains("memory"), qPrintable(err));
    }
    void aCompilerThatPrintsAHugeAmountOfWarningsDoesNotHang() {
        NEEDS_SH();
        QTemporaryDir dir;
        QDir(dir.path()).mkpath("src");
        QFile(dir.filePath("src/a.c")).open(QIODevice::WriteOnly);
        QFile fake(dir.filePath("fakecc"));
        fake.open(QIODevice::WriteOnly);
        // 2 MB on stderr and 2 MB on stdout (far beyond any pipe buffer), then the object, exit 0
        fake.write("#!/bin/sh\nout=; while [ $# -gt 0 ]; do case \"$1\" in -o) out=$2; shift;; esac; shift; done\n"
                   "head -c 2000000 /dev/zero | tr '\\0' 'w' >&2\nhead -c 2000000 /dev/zero | tr '\\0' 'o'\necho obj > \"$out\"\n");
        fake.close();
        fake.setPermissions(fake.permissions() | QFileDevice::ExeOwner);
        auto jobs = BuildRunner::PlanCompileJobs(dir.filePath("src"), dir.filePath("obj"), {"a.c"}, {});
        std::atomic<bool> cancel{false};
        std::thread watchdog([&] { for (int i = 0; i < 100 && !cancel; ++i) QThread::msleep(100); cancel = true; });
        QString err;
        const bool ok = BuildRunner::RunCompileJob(dir.filePath("fakecc"), jobs[0], &err, &cancel);
        const bool hung = cancel.load();
        cancel = true;
        watchdog.join();
        QVERIFY2(!hung && ok, "the compiler blocked on a full output pipe");
    }
    void failingCompilerRetainsBoundedDiagnosticTail() {
        NEEDS_SH();
        QTemporaryDir dir;
        QDir(dir.path()).mkpath("src");
        QFile(dir.filePath("src/a.c")).open(QIODevice::WriteOnly);
        QFile fake(dir.filePath("fakecc"));
        QVERIFY(fake.open(QIODevice::WriteOnly));
        fake.write("#!/bin/sh\nhead -c 2000000 /dev/zero | tr '\\0' 'w' >&2\n"
                   "printf '\\nFINAL DIAGNOSTIC\\n' >&2\nexit 1\n");
        fake.close();
        fake.setPermissions(fake.permissions() | QFileDevice::ExeOwner);
        auto jobs = BuildRunner::PlanCompileJobs(dir.filePath("src"), dir.filePath("obj"), {"a.c"}, {});
        QString err;
        QVERIFY(!BuildRunner::RunCompileJob(dir.filePath("fakecc"), jobs[0], &err));
        QVERIFY(err.contains("FINAL DIAGNOSTIC"));
        QVERIFY(err.contains("truncated"));
        QVERIFY(err.size() < 66 * 1024);
        QVERIFY(!QFileInfo::exists(jobs[0].object));
        QVERIFY(!QFileInfo::exists(jobs[0].marker));
        QVERIFY(fake.open(QIODevice::WriteOnly | QIODevice::Truncate));
        fake.write("#!/bin/sh\nprintf 'No space left on device\\n' >&2\n"
                   "head -c 2000000 /dev/zero | tr '\\0' 'w' >&2\nexit 1\n");
        fake.close();
        QVERIFY(!BuildRunner::RunCompileJob(dir.filePath("fakecc"), jobs[0], &err));
        QVERIFY2(err.contains("Out of disk space"), qPrintable(err));
    }
    void aLinkerThatCannotStartIsAnErrorNotAnEndlessWait() {
        QTemporaryDir dir;
        std::atomic<bool> cancel{false};
        std::thread watchdog([&] { for (int i = 0; i < 50 && !cancel; ++i) QThread::msleep(100); cancel = true; });
        QString err;
        const bool ok = BuildRunner::LinkModule(dir.filePath("no-such-linker"), {"-shared"}, {"-lm"}, {}, {"a.o"}, dir.filePath("out.so"),
                                                dir.filePath("out.rsp"), &err, &cancel);
        const bool hung = cancel.load();
        cancel = true;
        watchdog.join();
        QVERIFY2(!hung, "the link wait never ended");
        QVERIFY(!ok);
        QVERIFY2(err.contains("start"), qPrintable(err));
    }
    void aThousandsOfObjectsGoInAResponseFileNotOnTheCommandLine() {
        NEEDS_SH();
        QTemporaryDir dir;
        QFile fake(dir.filePath("fakeld"));
        fake.open(QIODevice::WriteOnly);
        // records its own command line length and copies the response file, then writes the -o file
        fake.write(("#!/bin/sh\nout=; for a in \"$@\"; do case \"$prev\" in -o) out=$a;; esac; prev=$a; done\n"
                    "echo \"$*\" | wc -c > " + dir.filePath("cmdlen").toLocal8Bit() + "\n"
                    "for a in \"$@\"; do case \"$a\" in @*) cp \"${a#@}\" " + dir.filePath("rsp.copy").toLocal8Bit() + ";; esac; done\n"
                    "echo dll > \"$out\"\n"));
        fake.close();
        fake.setPermissions(fake.permissions() | QFileDevice::ExeOwner);
        QStringList objects;
        for (int i = 0; i < 6000; ++i) objects << QString("/very/long/work folder/path/to/object/recompiled_main_%1.c.o").arg(i);
        QString err;
        QVERIFY2(BuildRunner::LinkModule(dir.filePath("fakeld"), {"-shared", "--target=x"}, {"-lm"}, {"/b/builtins.a"}, objects, dir.filePath("out.so"),
                                         dir.filePath("out.rsp"), &err), qPrintable(err));
        QFile len(dir.filePath("cmdlen"));
        QVERIFY(len.open(QIODevice::ReadOnly));
        QVERIFY2(len.readAll().trimmed().toInt() < 2000, "the objects were passed on the command line");
        QFile rsp(dir.filePath("rsp.copy"));
        QVERIFY(rsp.open(QIODevice::ReadOnly));
        const QList<QByteArray> lines = rsp.readAll().split('\n');
        QCOMPARE(lines.value(0), QByteArray("\"/very/long/work folder/path/to/object/recompiled_main_0.c.o\""));
        QCOMPARE(lines.size(), 6000 + 1); // every object, one per line, plus the empty piece after the trailing newline
    }
    void aPieceWithAnObjectButNoMarkerIsPlannedAgain() {
        QTemporaryDir dir;
        QDir(dir.path()).mkpath("src");
        QDir(dir.path()).mkpath("obj");
        for (const char* n : {"a_p0.c", "b_p0.c", "b_hot.c"}) QFile(dir.filePath(QString("src/") + n)).open(QIODevice::WriteOnly);
        // a_p0 finished (object + marker), b_p0 has an object but no marker (interrupted), b_hot has nothing
        for (const char* f : {"a_p0.c.o", "a_p0.c.o.done", "b_p0.c.o"}) QFile(dir.filePath(QString("obj/") + f)).open(QIODevice::WriteOnly);
        const auto jobs = BuildRunner::PlanCompileJobs(dir.filePath("src"), dir.filePath("obj"), {"a_p0.c", "b_p0.c", "b_hot.c"}, {"b_hot.c"});
        QCOMPARE(jobs.size(), 3);
        QVERIFY(BuildRunner::IsDone(jobs[0]));
        QVERIFY(!BuildRunner::IsDone(jobs[1]));
        QVERIFY(!BuildRunner::IsDone(jobs[2]));
        QVERIFY(jobs[2].hot && !jobs[1].hot);
        QVERIFY(jobs[1].args.contains("-O0") && !jobs[2].args.contains("-O0"));
        QVERIFY(jobs[2].args.contains("-O2") && jobs[2].args.contains("-march=" + BuildRunner::TargetArch()));
        QCOMPARE(jobs[2].args.contains("-DRECOMP_GUARD_WHOLE=1"), BuildRunner::FastCode());
        QCOMPARE(jobs[2].args.contains("-DRECOMP_DIRECT_MEM=1"), BuildRunner::DirectMemory());
    }
    void directMemoryFollowsFastCodeUnlessOptedOut() {
        qunsetenv("KARTRECOMP_NO_DIRECT_MEM");
        qputenv("KARTRECOMP_DIRECT_MEM", "1"); // whatever this PC's memory (Windows turns it off under 12 GB)
        QCOMPARE(BuildRunner::DirectMemory(), BuildRunner::FastCode());
        const bool fast = BuildRunner::FastCode();
        qputenv("KARTRECOMP_NO_DIRECT_MEM", "1");
        QVERIFY(!BuildRunner::DirectMemory());
        QCOMPARE(BuildRunner::FastCode(), fast);
        qunsetenv("KARTRECOMP_NO_DIRECT_MEM");
        qunsetenv("KARTRECOMP_DIRECT_MEM");
    }
    void aFinishedCompileWritesTheMarkerAndAFailedOneDoesNot() {
        NEEDS_SH();
        QTemporaryDir dir;
        QDir(dir.path()).mkpath("src");
        QDir(dir.path()).mkpath("obj");
        QFile(dir.filePath("src/ok.c")).open(QIODevice::WriteOnly);
        QFile(dir.filePath("src/bad.c")).open(QIODevice::WriteOnly);
        // a fake compiler: writes the -o file unless the source is bad.c
        QFile fake(dir.filePath("fakecc"));
        fake.open(QIODevice::WriteOnly);
        fake.write("#!/bin/sh\nout=; src=; while [ $# -gt 0 ]; do case \"$1\" in -o) out=$2; shift;; *.c) src=$1;; esac; shift; done\n"
                   "case \"$src\" in *bad.c) echo boom >&2; exit 1;; esac; echo obj > \"$out\"\n");
        fake.close();
        fake.setPermissions(fake.permissions() | QFileDevice::ExeOwner);
        auto jobs = BuildRunner::PlanCompileJobs(dir.filePath("src"), dir.filePath("obj"), {"ok.c", "bad.c"}, {});
        QVERIFY(BuildRunner::RunCompileJob(dir.filePath("fakecc"), jobs[0], nullptr));
        QVERIFY(BuildRunner::IsDone(jobs[0]));
        QString err;
        QVERIFY(!BuildRunner::RunCompileJob(dir.filePath("fakecc"), jobs[1], &err));
        QVERIFY(!BuildRunner::IsDone(jobs[1]));
        QVERIFY(err.contains("boom"));
    }
    void aBuildCompilesEveryModuleSourceIncludingTheIndexFile() {
        NEEDS_SH();
        QTemporaryDir dir;
        const auto touch = [&](const QString& rel, const QByteArray& text = {}) {
            QDir().mkpath(QFileInfo(dir.filePath(rel)).absolutePath());
            QFile f(dir.filePath(rel));
            f.open(QIODevice::WriteOnly);
            f.write(text);
        };
        // a minimal export: module rtld with a runtime, an export file, the module's index file and one generated unit
        touch("export/rtld/recomp_export.c");
        touch("export/rtld/recomp_runtime.c");
        touch("export/rtld/src/recompiled_rtld.c");
        touch("export/rtld/src/recompiled_rtld_0.c",
              "static uint32_t recomp_gg_seen[4];\nvoid blk_rtld_0000000000000000(GuestContext* c){\n}\n"
              "const struct _recomp_ent _seg_rtld_0[] = {\n};\n");
        QFile fake(dir.filePath("fakecc"));
        fake.open(QIODevice::WriteOnly);
        fake.write(("#!/bin/sh\necho \"$@\" >> " + dir.filePath("calls.log") + "\nout=; while [ $# -gt 0 ]; do case \"$1\" in -o) out=$2; shift;; esac; shift; done\necho obj > \"$out\"\n").toLocal8Bit());
        fake.close();
        fake.setPermissions(fake.permissions() | QFileDevice::ExeOwner);
        BuildPlan plan;
        plan.exportDir = dir.filePath("export");
        plan.workDir = dir.filePath("work");
        plan.outDir = dir.filePath("out");
        plan.compiler = dir.filePath("fakecc");
        plan.compileArgs = {"--sysroot=/toolchain/sysroot"};
        plan.linkArgs = {"-nostdlib", "-lm"};
        plan.jobs = 2;
        const auto result = BuildRunner::Build(plan, nullptr);
        QVERIFY2(result.ok, qPrintable(result.message));
        QFile log(dir.filePath("calls.log"));
        log.open(QIODevice::ReadOnly);
        const QByteArray calls = log.readAll();
        QVERIFY(calls.contains("recompiled_rtld.c"));          // the index file (defines _recomp_index_view)
        QVERIFY(calls.contains("recompiled_rtld_0_p0.c"));     // a split piece
        QVERIFY(calls.contains("recomp_runtime.c") && calls.contains("recomp_export.c"));
        QVERIFY(QFile::exists(dir.filePath("out/" + BuildRunner::ModuleFileName("rtld"))));
        // compile args go to every compile, link args only to the link
        for (const QByteArray& line : calls.split('\n')) {
            if (line.contains(" -c ")) QVERIFY2(line.contains("--sysroot=/toolchain/sysroot") && !line.contains("-nostdlib"), line.constData());
            if (line.contains("-shared")) QVERIFY2(line.contains("-nostdlib") && !line.contains("--sysroot"), line.constData());
        }
    }
};
QTEST_APPLESS_MAIN(TestBuildRunner)
#include "test_build_runner.moc"
