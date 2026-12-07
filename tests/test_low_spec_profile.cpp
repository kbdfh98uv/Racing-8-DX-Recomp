// SPDX-License-Identifier: GPL-3.0-or-later
#include "low_spec_profile.h"
#include <QtTest/QtTest>
class LowSpecProfileTest : public QObject {
    Q_OBJECT
private slots:
    void hardware() {
        using namespace LowSpecProfile;
        QVERIFY(Recommended(4, 16ull << 30));
        QVERIFY(Recommended(8, RamLimit));
        QVERIFY(!Recommended(8, RamLimit + 1));
        QVERIFY(!Recommended(-1, 0));
        QVERIFY(Recommended(4, 0));
        QVERIFY(Recommended(-1, 4ull << 30));
    }
    void effects() {
        for (int i = 0; i < 3; ++i) {
            QProcessEnvironment env;
            LowSpecProfile::Apply(env, true);
            LowSpecProfile::ApplyEffects(env, i);
            const QString modes[] = {"minimum", "medium", "original"};
            const QString factors[] = {"0.35", "0.65", "1.0"};
            QCOMPARE(env.value("KARTRECOMP_LOW_SPEC_EFFECTS"), modes[i]);
            QCOMPARE(env.value("KARTRECOMP_LOW_SPEC_PARTICLES"), factors[i]);
            QCOMPARE(env.value("KARTRECOMP_NATIVE_PIPELINE_WORKERS"), QStringLiteral("3"));
            env.insert("KARTRECOMP_LOW_SPEC_PARTICLES", "0.9");
            LowSpecProfile::ApplyEffects(env, 0);
            QCOMPARE(env.value("KARTRECOMP_LOW_SPEC_PARTICLES"), QStringLiteral("0.9"));
        }
        QProcessEnvironment off;
        LowSpecProfile::Apply(off, false);
        LowSpecProfile::ApplyEffects(off, 0);
        QVERIFY(!off.contains("KARTRECOMP_LOW_SPEC_EFFECTS"));
    }
    void environment() {
        QProcessEnvironment env;
        LowSpecProfile::Apply(env, true);
        QCOMPARE(env.value("KARTRECOMP_LOW_SPEC"), QStringLiteral("1"));
        QCOMPARE(env.value("KARTRECOMP_NATIVE_DEVICE_CONTEXT"), QStringLiteral("1"));
        QCOMPARE(env.value("KARTRECOMP_LOW_SPEC_RT"), QStringLiteral("540"));
        QVERIFY(!env.contains("KARTRECOMP_LOW_SPEC_RT_TRACE"));
        env.insert("KARTRECOMP_LOW_SPEC_RT", "720");
        LowSpecProfile::Apply(env, true);
        QCOMPARE(env.value("KARTRECOMP_LOW_SPEC_RT"), QStringLiteral("720"));
        LowSpecProfile::Apply(env, false);
        QCOMPARE(env.value("KARTRECOMP_LOW_SPEC"), QStringLiteral("0"));
    }
};
QTEST_GUILESS_MAIN(LowSpecProfileTest)
#include "test_low_spec_profile.moc"
