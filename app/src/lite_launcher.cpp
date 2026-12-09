// SPDX-License-Identifier: GPL-3.0-or-later
// Small first-party frontend; the existing strict setup and engine own all game data.
#include <QApplication>
#include <QCheckBox>
#include <QCloseEvent>
#include <QComboBox>
#include <QDir>
#include <QFileDialog>
#include <QFileInfo>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QProcess>
#include <QPushButton>
#include <QStackedWidget>
#include <QTimer>
#include <QVBoxLayout>
#include "game_package.h"
#include "setup_paths.h"
#include "storage.h"

namespace {
QString SetupTool() {
    QString name = QStringLiteral("kartrecomp-setup");
#ifdef Q_OS_WIN
    name += QStringLiteral(".exe");
#endif
    return QDir(QCoreApplication::applicationDirPath()).filePath(name);
}

class LiteWindow final : public QWidget {
public:
    LiteWindow() {
        setWindowTitle(QStringLiteral("mk8dx-lite"));
        resize(620, 450);
        auto* outer = new QVBoxLayout(this);
        auto* title = new QLabel(QStringLiteral("<b>mk8dx-lite</b> — Native AOT"), this);
        outer->addWidget(title);
        outer->addWidget(new QLabel(tr("Prepare your own game files once, then play. No online services or WebView."), this));
        mode = new QComboBox(this);
        mode->addItems({tr("Already extracted ExeFS / RomFS"), tr("Game packages")});
        outer->addWidget(mode);
        pages = new QStackedWidget(this);
        auto* extracted = new QWidget(pages);
        auto* ef = new QFormLayout(extracted);
        exefs = AddPath(ef, tr("ExeFS folder"), true);
        romfs = AddPath(ef, tr("RomFS folder or image"), true, true);
        pages->addWidget(extracted);
        auto* packaged = new QWidget(pages);
        auto* pf = new QFormLayout(packaged);
        base = AddPath(pf, tr("Base game"), false);
        update = AddPath(pf, tr("Update"), false);
        keys = AddPath(pf, tr("Console keys"), false);
        firmware = AddPath(pf, tr("Firmware folder or ZIP"), true, true);
        pages->addWidget(packaged);
        outer->addWidget(pages);
        connect(mode, &QComboBox::currentIndexChanged, pages, &QStackedWidget::setCurrentIndex);
        portable = new QCheckBox(tr("Build portable x86-64 (SSE2 generated code)"), this);
        portable->setToolTip(tr("Does not lower the existing engine's own CPU/GPU requirements."));
        portable->setChecked(true);
        outer->addWidget(portable);
        skip = new QCheckBox(tr("Skip optional pipeline precompile"), this);
        outer->addWidget(skip);
        fullscreen = new QCheckBox(tr("Fullscreen"), this);
        outer->addWidget(fullscreen);
        auto* actions = new QHBoxLayout;
        prepare = new QPushButton(tr("Prepare"), this);
        verify = new QPushButton(tr("Verify"), this);
        play = new QPushButton(tr("Play"), this);
        play->setDefault(false);
        actions->addWidget(prepare); actions->addWidget(verify); actions->addWidget(play);
        outer->addLayout(actions);
        status = new QLabel(this);
        status->setWordWrap(true);
        outer->addWidget(status);
        log = new QPlainTextEdit(this);
        log->setReadOnly(true);
        log->setMaximumBlockCount(200);
        outer->addWidget(log, 1);
        child.setProcessChannelMode(QProcess::MergedChannels);
        connect(&child, &QProcess::readyReadStandardOutput, this, [this] {
            const auto data = child.readAllStandardOutput();
            log->appendPlainText(QString::fromLocal8Bit(data.right(16384)));
        });
        connect(&child, &QProcess::errorOccurred, this, [this](QProcess::ProcessError e) {
            if (e == QProcess::FailedToStart) {
                log->appendPlainText(child.errorString());
                Refresh();
            }
        });
        connect(&child, qOverload<int, QProcess::ExitStatus>(&QProcess::finished), this,
                [this](int code, QProcess::ExitStatus e) {
            log->appendPlainText(e == QProcess::NormalExit && code == 0
                ? tr("Completed successfully.") : tr("Failed (exit %1).").arg(code));
            Refresh();
        });
        connect(prepare, &QPushButton::clicked, this, [this] { Prepare(); });
        connect(verify, &QPushButton::clicked, this, [this] { Run({QStringLiteral("verify")}); });
        connect(play, &QPushButton::clicked, this, [this] { Play(); });
        Refresh();
    }

protected:
    void closeEvent(QCloseEvent* event) override {
        // Do not silently kill a compiler or mutate a partially prepared game.
        if (child.state() != QProcess::NotRunning) {
            status->setText(tr("Preparation/verification is still running."));
            event->ignore();
        } else QWidget::closeEvent(event);
    }

private:
    QLineEdit* AddPath(QFormLayout* form, const QString& label, bool directory, bool either = false) {
        auto* row = new QWidget(this);
        auto* layout = new QHBoxLayout(row);
        layout->setContentsMargins(0, 0, 0, 0);
        auto* field = new QLineEdit(row);
        layout->addWidget(field, 1);
        auto button = [&](const QString& caption, bool dir) {
            auto* browse = new QPushButton(caption, row);
            layout->addWidget(browse);
            connect(browse, &QPushButton::clicked, this, [this, field, dir] {
                const QString result = dir ? QFileDialog::getExistingDirectory(this, tr("Select folder"))
                                           : QFileDialog::getOpenFileName(this, tr("Select file"));
                if (!result.isEmpty()) field->setText(result);
            });
        };
        button(directory ? tr("Folder") : tr("Browse"), directory);
        if (either) button(tr("File"), false);
        form->addRow(label, row);
        return field;
    }

    QString Problem() const {
        if (Storage::Missing()) return tr("The selected storage device is unavailable.");
        const auto paths = BuilderPaths::Detect();
        const auto layout = DataLayout::Default();
        return GamePackage::Installed(layout, DataLayout::ConfigRoot(), paths.engine, paths.engineVersion).problems();
    }

    void Refresh() {
        const bool busy = child.state() != QProcess::NotRunning;
        const bool tool = QFileInfo(SetupTool()).isExecutable();
        const auto problem = busy ? tr("Working...") : Problem();
        prepare->setEnabled(!busy && tool && !Storage::Missing());
        verify->setEnabled(!busy && tool && problem.isEmpty());
        play->setEnabled(!busy && problem.isEmpty());
        mode->setEnabled(!busy); pages->setEnabled(!busy);
        portable->setEnabled(!busy); skip->setEnabled(!busy);
        fullscreen->setEnabled(!busy);
        status->setText(busy ? tr("Working...") : !tool ? tr("Setup helper not found next to launcher.")
            : problem.isEmpty() ? tr("Installed build found. The engine will validate native modules.")
                                : problem);
    }

    void Run(QStringList args, bool building = false) {
        if (child.state() != QProcess::NotRunning || !QFileInfo(SetupTool()).isExecutable()) return;
        auto env = QProcessEnvironment::systemEnvironment();
        if (building && portable->isChecked()) env.insert("KARTRECOMP_TARGET_ARCH", "x86-64");
        child.setProcessEnvironment(env);
        child.setProgram(SetupTool());
        child.setArguments(args);
        log->clear();
        child.start();
        Refresh();
    }

    void Prepare() {
        if (Storage::Missing()) return;
        QStringList args{QStringLiteral("--keep-originals")};
        const auto value = [](QLineEdit* e) { return QFileInfo(e->text()).absoluteFilePath(); };
        const auto file = [](QLineEdit* e) { return !e->text().isEmpty() && QFileInfo(e->text()).isFile(); };
        const auto dir = [](QLineEdit* e) { return !e->text().isEmpty() && QFileInfo(e->text()).isDir(); };
        if (mode->currentIndex() == 0) {
            if (!dir(exefs) || (!dir(romfs) && !file(romfs))) {
                status->setText(tr("Select an ExeFS folder and a RomFS folder or image.")); return;
            }
            args << "--exefs" << value(exefs) << "--romfs" << value(romfs);
        } else {
            if (!file(base) || !file(update) || !file(keys) || (!dir(firmware) && !file(firmware))) {
                status->setText(tr("Select all four private game inputs.")); return;
            }
            args << "--base" << value(base) << "--update" << value(update)
                 << "--keys" << value(keys) << "--firmware" << value(firmware);
        }
        if (Problem().isEmpty() && QMessageBox::question(this, tr("Prepare again"),
                tr("Rebuild the installed game? Original input files will be kept.")) != QMessageBox::Yes) return;
        if (skip->isChecked()) args << "--skip-pipeline-precompile";
        Run(args, true);
    }

    void Play() {
        if (child.state() != QProcess::NotRunning || Storage::Missing()) return;
        const auto layout = DataLayout::Default();
        const auto config = DataLayout::ConfigRoot();
        const auto paths = BuilderPaths::Detect();
        const auto package = GamePackage::Installed(layout, config, paths.engine, paths.engineVersion);
        const auto problem = package.problems();
        if (!problem.isEmpty()) { status->setText(problem); return; }

        auto env = package.launchEnvironment();
        // Mirror the installed-package identity checks. A launch.env entry
        // must not redirect the selected content, module or configuration roots.
        auto expected = QProcessEnvironment::systemEnvironment();
        expected.insert("KARTRECOMP_APP_NAME", "kartrecomp");
#ifdef Q_OS_WIN
        const bool own = true;
        expected.insert("XDG_CONFIG_HOME", QFileInfo(config).absolutePath());
#else
        const bool own = layout.dataRoot != DataLayout::Standard().dataRoot;
#endif
        if (own) {
            expected.insert("XDG_DATA_HOME", QFileInfo(layout.dataRoot).absolutePath());
            expected.insert("XDG_CACHE_HOME", QFileInfo(layout.cacheRoot).absolutePath());
        }
        for (const auto& key : {"XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                                "KARTRECOMP_APP_NAME", "KARTRECOMP_ENGINE", "KARTRECOMP_EXPORTER"}) {
            if (env.value(key) != expected.value(key)) {
                status->setText(tr("Conflicting launch.env setting: %1").arg(QString::fromLatin1(key))); return;
            }
        }
        if (layout.decrypted()) {
            if (env.value("KARTRECOMP_DECRYPTED") != "1" || env.value("KARTRECOMP_ROMFS_DIR") != layout.decryptedRomfs()) {
                status->setText(tr("Conflicting decrypted content settings.")); return;
            }
        } else if (env.contains("KARTRECOMP_DECRYPTED") || env.contains("KARTRECOMP_ROMFS_DIR")) {
            status->setText(tr("Unexpected decrypted content settings.")); return;
        }
        if (!QDir().mkpath(config)) { status->setText(tr("Cannot create configuration directory.")); return; }
        QProcess engine;
        engine.setProgram(package.executable());
        engine.setArguments(package.launchArguments(fullscreen->isChecked()));
        engine.setWorkingDirectory(package.workingDirectory());
        engine.setProcessEnvironment(env);
        engine.setProcessChannelMode(QProcess::MergedChannels);
        engine.setStandardOutputFile(QDir(config).filePath(QStringLiteral("lite-launch.log")), QIODevice::Truncate);
        if (!engine.startDetached()) { status->setText(tr("Engine could not be started.")); return; }
        // The strict native loader still decides whether the game may run.
        // No launcher process remains resident during gameplay.
        QApplication::quit();
    }

    QComboBox* mode;
    QStackedWidget* pages;
    QLineEdit *exefs, *romfs, *base, *update, *keys, *firmware;
    QCheckBox *portable, *skip, *fullscreen;
    QPushButton *prepare, *verify, *play;
    QLabel* status;
    QPlainTextEdit* log;
    QProcess child;
};
}

int main(int argc, char** argv) {
    QApplication app(argc, argv);
    QApplication::setOrganizationName(QStringLiteral("KartRecomp"));
    QApplication::setApplicationName(QStringLiteral("KartRecomp"));
    QApplication::setApplicationDisplayName(QStringLiteral("mk8dx-lite"));
    DataLayout::ApplyRecompLauncherData();
    LiteWindow window;
    window.show();
    if (app.arguments().contains(QStringLiteral("--smoke-test"))) {
        QTimer::singleShot(0, [] { QApplication::quit(); });
    }
    return app.exec();
}
